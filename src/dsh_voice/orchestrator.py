"""Voice input to DSH to speech output orchestration."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Protocol, Self

from .audio import AudioPlayer, AudioRecorder, Recording
from .config import AppConfig
from .deepseek import DeepSeekSpeechClient
from .doubao_tts import DoubaoSpeechClient
from .dsh_bridge import DshAgentBridge
from .errors import AudioDeviceError, NoSpeechError, NoTranscriptError
from .identity_events import IdentityVoiceEventStore
from .sensevoice import SenseVoiceSpeechClient
from .speech_input import SpeechObservation
from .status import StatusWriter, describe_device
from .transcript import TranscriptRefiner
from .turn_detection import PipecatTurnDetector

logger = logging.getLogger(__name__)


class Recognizer(Protocol):
    def transcribe(self, wav_bytes: bytes) -> str | SpeechObservation: ...


class Agent(Protocol):
    def ask(self, text: str) -> str: ...


class Speaker(Protocol):
    def play_pcm_stream(self, chunks: object, *, source_rate: int = 24_000) -> None: ...


class Transcriber(Protocol):
    def tts_segments(self, text: str) -> object: ...


class TranscriptProcessor(Protocol):
    def process(self, raw_text: str) -> str: ...


class PassthroughTranscriptProcessor:
    def process(self, raw_text: str) -> str:
        return raw_text.strip()


class VoiceAssistant:
    """One serialized voice conversation loop with the real DSH agent."""

    def __init__(
        self,
        config: AppConfig,
        *,
        recorder: AudioRecorder | None = None,
        recognizer: Recognizer | None = None,
        agent: Agent | None = None,
        speaker: Speaker | None = None,
        tts: Transcriber | None = None,
        transcript_processor: TranscriptProcessor | None = None,
        turn_detector: PipecatTurnDetector | None = None,
    ):
        self.config = config
        self._closeables: list[object] = []
        if recorder is None:
            if turn_detector is None and config.turn_detection.enabled:
                turn_detector = PipecatTurnDetector(config.turn_detection)
                self._closeables.append(turn_detector)
            recorder = AudioRecorder(
                config.audio,
                turn_detector=turn_detector,
            )
        self.turn_detector = turn_detector or getattr(recorder, "turn_detector", None)
        self.recorder = recorder
        self.speaker = speaker or AudioPlayer(config.audio)
        ensure_turn_service = getattr(self.turn_detector, "ensure_service", None)
        if callable(ensure_turn_service):
            try:
                if not ensure_turn_service():
                    logger.warning(
                        "Pipecat service is unavailable; endpointing will use fallback"
                    )
            except Exception as exc:  # noqa: BLE001 - audio startup must still proceed
                logger.warning("Could not start Pipecat service: %s", exc)
        uses_real_speech = recognizer is None
        deepseek_speech: DeepSeekSpeechClient | None = None
        if recognizer is None:
            deepseek_speech = DeepSeekSpeechClient(config.deepseek)
            self._closeables.append(deepseek_speech)
            if config.speech_input.provider == "sensevoice":
                recognizer = SenseVoiceSpeechClient(
                    config.speech_input,
                    fallback=(
                        deepseek_speech
                        if config.speech_input.fallback_to_deepseek
                        else None
                    ),
                )
                self._closeables.append(recognizer)
            else:
                recognizer = deepseek_speech
        if tts is None and config.doubao_tts.usable:
            tts = DoubaoSpeechClient(config.doubao_tts)
            self._closeables.append(tts)
        if tts is None:
            if deepseek_speech is None:
                deepseek_speech = DeepSeekSpeechClient(config.deepseek)
                self._closeables.append(deepseek_speech)
            tts = deepseek_speech
        self.recognizer = recognizer
        self.tts = tts
        ensure_speech_service = getattr(self.recognizer, "ensure_service", None)
        if callable(ensure_speech_service):
            try:
                if not ensure_speech_service():
                    logger.warning(
                        "SenseVoice service is unavailable; DeepSeek ASR fallback "
                        "will be used for the next turn"
                    )
            except Exception as exc:  # noqa: BLE001 - DeepSeek fallback remains available
                logger.warning("Could not start SenseVoice service: %s", exc)
        if transcript_processor is None:
            if uses_real_speech:
                transcript_processor = TranscriptRefiner(
                    config.deepseek,
                    config.transcript,
                )
                self._closeables.append(transcript_processor)
            else:
                transcript_processor = PassthroughTranscriptProcessor()
        self.transcript_processor = transcript_processor
        self.agent = agent or DshAgentBridge(config)
        self._closeables.append(self.agent)
        self._identity_events = IdentityVoiceEventStore(
            config.identity_fusion.database_path
        )
        self._closeables.append(self._identity_events)
        self._runtime_session_id = f"voice-runtime-{uuid.uuid4().hex}"
        self.last_observation: SpeechObservation | None = None
        start_agent = getattr(self.agent, "start", None)
        if callable(start_agent):
            start_agent()
        self._pending_recording: Recording | None = None
        self._conversation_lock = threading.Lock()
        self._conversation_log = (
            config.storage.data_dir / "logs" / "conversation.log"
        )
        self._conversation_log.parent.mkdir(parents=True, exist_ok=True)
        self._conversation_log.touch(exist_ok=True)
        self.status = StatusWriter(
            config.storage.data_dir / "runtime" / "audio-status.json"
        )
        self.status.update(
            force=True,
            state="idle",
            input=describe_device(getattr(self.recorder, "device", None)),
            output=describe_device(getattr(self.speaker, "device", None)),
            turns=0,
        )

    def close(self) -> None:
        stop_playback = getattr(self.speaker, "stop_playback", None)
        if callable(stop_playback):
            stop_playback()
        first_error: Exception | None = None
        for item in reversed(self._closeables):
            close = getattr(item, "close", None)
            if not callable(close):
                continue
            try:
                close()
            except Exception as exc:  # noqa: BLE001 - close every owner before reporting
                logger.warning("Cleanup failed: %s", exc)
                first_error = first_error or exc
        self.status.close()

        if first_error is not None:

            raise first_error

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def handle_recording(self, recording: Recording) -> tuple[str, str]:
        """Transcribe, answer through DSH, and speak the response."""

        started = time.monotonic()
        self.status.update(
            force=True,
            state="transcribing",
            lastRecording={
                "atMs": int(time.time() * 1000),
                "durationSec": round(recording.duration_seconds, 2),
                "endpointProbability": recording.endpoint_probability,
                "silenceMs": recording.endpoint_silence_ms,
            },
            input=describe_device(getattr(self.recorder, "device", None)),
            error=None,
        )
        logger.info(
            "Recording ready: %.2fs at %d Hz, endpoint_probability=%s, "
            "endpoint_silence_ms=%s",
            recording.duration_seconds,
            recording.sample_rate,
            recording.endpoint_probability,
            recording.endpoint_silence_ms,
        )
        wav = recording.as_wav(16_000)
        if self.config.storage.keep_recordings:
            target = (
                self.config.recordings_path / f"utterance-{int(time.time() * 1000)}.wav"
            )
            target.write_bytes(wav)
            logger.info("Saved diagnostic recording to %s", target)
        recognized = self.recognizer.transcribe(wav)
        observation = (
            recognized
            if isinstance(recognized, SpeechObservation)
            else SpeechObservation.from_text(str(recognized))
        )
        if (
            observation.speaker_id
            and recording.duration_seconds < self.config.speech_input.speaker_min_seconds
        ):
            # A two-word utterance gives an unstable embedding; do not let it
            # decide who is speaking, or the owner becomes a stranger mid-chat.
            logger.info(
                "Short utterance (%.2fs < %.1fs): ignoring speaker attribution",
                recording.duration_seconds,
                self.config.speech_input.speaker_min_seconds,
            )
            observation = replace(
                observation,
                speaker_id=None,
                speaker_similarity=None,
                speaker_is_new=None,
            )
        self.last_observation = observation
        raw_transcript = observation.text
        transcript = self.transcript_processor.process(raw_transcript)
        if not transcript:
            raise NoTranscriptError("No meaningful speech remained after cleanup.")
        if observation.has_context:
            logger.info(
                "Speech context: provider=%s language=%s emotion=%s events=%s",
                observation.provider,
                observation.language,
                observation.emotion,
                observation.events,
            )
            self._append_conversation(
                "Speech context",
                json.dumps(observation.context_payload(), ensure_ascii=False),
            )
        if observation.speaker_id:
            self._identity_events.record_observation(
                observation.speaker_id,
                session_id=self._runtime_session_id,
                confidence=observation.speaker_similarity,
            )
        if self.turn_detector is not None:
            if self.turn_detector.observe_next_transcript(transcript):
                logger.info("Speech profile learned from a corrected endpoint")
            if recording.endpoint_probability is not None:
                self.turn_detector.record_endpoint(
                    prediction=_prediction_from_recording(recording),
                    silence_ms=recording.endpoint_silence_ms or 0,
                )
        asr_seconds = time.monotonic() - started
        self.status.update(
            lastTranscript=transcript,
            asrMs=int(asr_seconds * 1000),
            language=observation.language,
            emotion=observation.emotion,
            speakerId=observation.speaker_id,
        )
        if transcript != raw_transcript:
            logger.info("ASR raw transcript: %s", raw_transcript)
        logger.info("User transcript: %s", transcript)
        self._append_conversation("You", transcript)
        print(f"You: {transcript}", flush=True)
        logger.info("ASR completed in %.2fs", asr_seconds)

        dsh_started = time.monotonic()
        ask_for_speaker = getattr(self.agent, "ask_for_speaker", None)
        is_owner_voice = observation.speaker_id in set(
            self.config.identity.owner_speaker_ids
        )
        route_by_speaker = (
            self.config.identity.speaker_routing
            and bool(observation.speaker_id)
            and not is_owner_voice
            and callable(ask_for_speaker)
        )
        if route_by_speaker:
            response = ask_for_speaker(
                observation.agent_prompt(speaker_verified=False),
                speaker_id=observation.speaker_id,
            )
        else:
            response = self.agent.ask(
                observation.agent_prompt(
                    speaker_verified=True if is_owner_voice else None
                )
            )
        dsh_seconds = time.monotonic() - dsh_started
        self.status.update(
            lastResponse=response,
            dshMs=int(dsh_seconds * 1000),
            turns=int(self.status.snapshot().get("turns") or 0) + 1,
        )
        logger.info("Assistant response: %s", response)
        self._append_conversation("Assistant", response)
        print(f"DSH: {response}", flush=True)
        logger.info("DSH completed in %.2fs", dsh_seconds)

        interrupted = self._speak(response)
        if interrupted is not None:
            self._pending_recording = interrupted
            logger.info("Barge-in interrupted playback and captured a new utterance")
        self.status.update(force=True, state="listening", error=None)
        return transcript, response

    def _speak(self, response: str) -> Recording | None:
        self.status.update(force=True, state="speaking")
        chunks = self._tts_chunks(response)
        listen_for_barge_in = getattr(self.recorder, "listen_for_barge_in", None)
        stop_playback = getattr(self.speaker, "stop_playback", None)
        if (
            not self.config.audio.barge_in_enabled
            or not callable(listen_for_barge_in)
            or not callable(stop_playback)
        ):
            self.speaker.play_pcm_stream(chunks, source_rate=24_000)
            return None

        playback_active = threading.Event()
        playback_active.set()
        interrupted: list[Recording] = []
        listener_error: list[Exception] = []

        def listen() -> None:
            try:
                recording = listen_for_barge_in(
                    playback_active,
                    on_speech_start=stop_playback,
                )
                if recording is not None:
                    interrupted.append(recording)
            except NoSpeechError:
                return
            except AudioDeviceError as exc:
                listener_error.append(exc)
            except Exception as exc:  # noqa: BLE001 - playback must still finish
                listener_error.append(exc)

        listener = threading.Thread(
            target=listen,
            name="dsh-voice-barge-in",
            daemon=True,
        )
        listener.start()
        try:
            played = self.speaker.play_pcm_stream(chunks, source_rate=24_000)
            if played is False:
                logger.info(
                    "Playback stopped early: a listener-side interrupt fired "
                    "before the reply finished"
                )
        finally:
            playback_active.clear()
            listener.join(timeout=self.config.audio.max_utterance_seconds + 3)
        if listener.is_alive():
            logger.warning("Barge-in listener did not stop after playback ended")
        if listener_error:
            logger.warning("Barge-in unavailable for this reply: %s", listener_error[0])
        return interrupted[0] if interrupted else None

    def _tts_chunks(self, response: str):
        for index, (segment, chunks) in enumerate(self.tts.tts_segments(response)):
            logger.info("Speaking TTS segment %d (%d chars)", index + 1, len(segment))
            yield from chunks

    def _append_conversation(self, role: str, text: str) -> None:
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        with (
            self._conversation_lock,
            self._conversation_log.open("a", encoding="utf-8") as handle,
        ):
            handle.write(f"[{timestamp}] {role}:\n{text.rstrip()}\n\n")
            handle.flush()

    def run_once(self) -> tuple[str, str] | None:
        while True:
            try:
                if self._pending_recording is not None:
                    recording = self._pending_recording
                    self._pending_recording = None
                else:
                    self.status.update(state="listening")
                    recording = self.recorder.record()
                    self.status.update(
                        input=describe_device(getattr(self.recorder, "device", None))
                    )
            except NoSpeechError as exc:
                logger.info("%s", exc)
                return None
            except AudioDeviceError as exc:
                self.status.update(
                    force=True,
                    state="retrying",
                    error={
                        "atMs": int(time.time() * 1000),
                        "message": str(exc),
                    },
                )
                raise
            result = self.handle_recording(recording)
            if self._pending_recording is None:
                return result


def save_debug_recording(config: AppConfig, recording: Recording) -> Path:
    """Persist one diagnostic WAV and return its path."""

    target = config.recordings_path / f"utterance-{int(time.time() * 1000)}.wav"
    target.write_bytes(recording.as_wav(16_000))
    return target


def _prediction_from_recording(recording: Recording):
    from .turn_detection import TurnPrediction

    return TurnPrediction(
        complete=True,
        probability=recording.endpoint_probability or 0.0,
        model=recording.endpoint_model or "pipecat-smart-turn-v3.2",
    )
