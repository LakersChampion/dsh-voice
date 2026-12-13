"""Bluetooth audio capture, endpointing, resampling, and playback."""

from __future__ import annotations

import io
import logging
import math
import queue
import sys
import threading
import time
import wave
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

import numpy as np
import sounddevice as sd

from .config import AudioConfig
from .errors import AudioDeviceError, NoSpeechError
from .turn_detection import PipecatTurnDetector, TurnPrediction

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AudioDevice:
    """One PortAudio endpoint visible to the host."""

    index: int
    name: str
    host_api: int
    max_input_channels: int
    max_output_channels: int
    default_sample_rate: float


@dataclass(frozen=True)
class ResolvedDevice:
    """An endpoint selected for one direction and sample format."""

    index: int
    name: str
    sample_rate: int


@dataclass(frozen=True)
class Recording:
    """One endpointed utterance before cloud transcription."""

    samples: np.ndarray
    sample_rate: int
    duration_seconds: float
    endpoint_probability: float | None = None
    endpoint_silence_ms: int | None = None
    endpoint_model: str | None = None

    def as_wav(self, target_rate: int = 16_000) -> bytes:
        samples = resample_pcm16(self.samples, self.sample_rate, target_rate)
        return pcm16_to_wav(samples, target_rate)


class QueuedInputStream:
    """A blocking facade over PortAudio's callback-only WDM-KS input."""

    def __init__(
        self,
        *,
        device: int,
        samplerate: int,
        blocksize: int,
    ):
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=128)
        self._overflow = False
        try:
            self._stream = sd.InputStream(
                device=device,
                samplerate=samplerate,
                channels=1,
                dtype="int16",
                blocksize=blocksize,
                callback=self._callback,
            )
        except Exception as exc:
            raise AudioDeviceError(
                "Cannot open the Bluetooth microphone. Make sure the headset is "
                "connected and Windows is using its Hands-Free endpoint."
            ) from exc

    def _callback(self, indata, _frames, _time, status) -> None:
        if status:
            self._overflow = True
        block = indata[:, 0].copy() if indata.ndim == 2 else indata.copy()
        try:
            self._queue.put_nowait(block)
        except queue.Full:
            self._overflow = True

    def __enter__(self) -> Self:
        try:
            self._stream.start()
        except Exception as exc:
            self._stream.close()
            raise AudioDeviceError(
                "The Bluetooth microphone endpoint exists but cannot start. "
                "Reconnect the headset or select another input endpoint."
            ) from exc
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self._stream.stop()
        self._stream.close()

    def read(self, timeout: float = 2.0) -> tuple[np.ndarray, bool]:
        try:
            block = self._queue.get(timeout=timeout)
        except queue.Empty as exc:
            raise AudioDeviceError(
                "Timed out waiting for Bluetooth microphone audio."
            ) from exc
        overflow = self._overflow
        self._overflow = False
        return block, overflow


class CallbackOutput:
    """A bounded callback output queue for PortAudio backends without write()."""

    def __init__(
        self,
        *,
        device: int,
        samplerate: int,
        blocksize: int,
        max_buffer_samples: int | None = None,
    ):
        self._samples: deque[np.ndarray] = deque()
        self._pending = 0
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._max_buffer_samples = max_buffer_samples or samplerate * 3
        self._stopped = False
        try:
            self._stream = sd.OutputStream(
                device=device,
                samplerate=samplerate,
                channels=1,
                dtype="int16",
                blocksize=blocksize,
                callback=self._callback,
            )
        except Exception as exc:
            raise AudioDeviceError(
                "Cannot open the Bluetooth output endpoint. Reconnect the headset."
            ) from exc

    def _callback(self, outdata, frames, _time, _status) -> None:
        if outdata.ndim == 2:
            destination = outdata[:, 0]
        else:
            destination = outdata
        destination.fill(0)
        written = 0
        with self._lock:
            if self._stopped:
                return
            while written < frames and self._samples:
                block = self._samples[0]
                count = min(frames - written, len(block))
                destination[written : written + count] = block[:count]
                written += count
                if count == len(block):
                    self._samples.popleft()
                else:
                    self._samples[0] = block[count:]
                self._pending -= count
            self._condition.notify_all()

    def __enter__(self) -> Self:
        try:
            self._stream.start()
        except Exception as exc:
            self._stream.close()
            raise AudioDeviceError(
                "The Bluetooth output endpoint exists but cannot start. "
                "Reconnect the headset or select another output endpoint."
            ) from exc
        return self

    def __exit__(self, *_exc_info: object) -> None:
        if not self._stopped:
            try:
                self.drain(timeout=10.0)
            except AudioDeviceError as exc:
                logger.warning("Bluetooth output did not drain cleanly: %s", exc)
                self.stop()
        self._stream.stop()
        self._stream.close()

    def write(self, samples: np.ndarray) -> None:
        pcm = np.asarray(samples, dtype=np.int16).reshape(-1).copy()
        if not pcm.size:
            return
        with self._condition:
            if self._stopped:
                return
            while self._pending >= self._max_buffer_samples:
                if self._stopped:
                    return
                self._condition.wait(timeout=0.25)
            self._samples.append(pcm)
            self._pending += len(pcm)

    def stop(self) -> None:
        """Discard queued audio and keep subsequent output callbacks silent."""

        with self._condition:
            self._stopped = True
            self._samples.clear()
            self._pending = 0
            self._condition.notify_all()

    def drain(self, timeout: float = 30.0) -> None:
        end = time.monotonic() + timeout
        with self._condition:
            while time.monotonic() < end:
                if self._pending == 0 or self._stopped:
                    return
                remaining = max(0.01, min(0.25, end - time.monotonic()))
                self._condition.wait(timeout=remaining)
        raise AudioDeviceError("Timed out draining Bluetooth audio output.")


def list_audio_devices() -> list[AudioDevice]:
    """Return every PortAudio endpoint with its channel capabilities."""

    try:
        devices = sd.query_devices()
    except Exception as exc:
        raise AudioDeviceError(f"Cannot enumerate audio devices: {exc}") from exc
    result: list[AudioDevice] = []
    for index, item in enumerate(devices):
        result.append(
            AudioDevice(
                index=index,
                name=str(item["name"]),
                host_api=int(item["hostapi"]),
                max_input_channels=int(item["max_input_channels"]),
                max_output_channels=int(item["max_output_channels"]),
                default_sample_rate=float(item["default_samplerate"]),
            )
        )
    return result


_HOST_API_PRIORITY = (
    "Windows WASAPI",
    "Windows DirectSound",
    "MME",
    "Windows WDM-KS",
)


def _host_api_rank(index: int) -> int:
    """Prefer shared-mode APIs: WDM-KS is exclusive and bypasses the mixer.

    A Bluetooth headset exposes the same name on several host APIs. WDM-KS is
    listed last because it takes the device exclusively, which silently starves
    every other application (OBS, browsers, conference calls) of audio.
    """

    try:
        name = str(sd.query_hostapis(index)["name"])
    except (sd.PortAudioError, IndexError, KeyError, TypeError):
        return len(_HOST_API_PRIORITY) + 1
    try:
        return _HOST_API_PRIORITY.index(name)
    except ValueError:
        return len(_HOST_API_PRIORITY)


def _selector_matches(selector: str | int, device: AudioDevice) -> bool:
    if isinstance(selector, int) or selector.strip().isdigit():
        return device.index == int(selector)
    needle = str(selector).strip().casefold()
    return needle in device.name.casefold()


def resolve_device(
    selector: str | int | None,
    direction: Literal["input", "output"],
    requested_rate: int = 0,
) -> ResolvedDevice:
    """Resolve an index or case-insensitive name substring to one endpoint."""

    devices = list_audio_devices()
    candidates = [
        device
        for device in devices
        if (
            device.max_input_channels > 0
            if direction == "input"
            else device.max_output_channels > 0
        )
    ]
    if selector is None or str(selector).strip() == "":
        default = sd.default.device[0 if direction == "input" else 1]
        if default is not None and int(default) >= 0:
            selector = int(default)
        else:
            raise AudioDeviceError(
                f"No default {direction} device is configured. "
                "Set the endpoint name in config.toml."
            )

    matches = [device for device in candidates if _selector_matches(selector, device)]
    if not matches:
        available = "\n".join(
            f"  {device.index}: {device.name}" for device in candidates
        )
        raise AudioDeviceError(
            f"No {direction} device matches {selector!r}. Available endpoints:\n{available}"
        )

    matches.sort(key=lambda item: _host_api_rank(item.host_api))
    selected = matches[0]
    rate = requested_rate or round(selected.default_sample_rate)
    if requested_rate:
        for device in matches:
            if _supports_rate(device, direction, requested_rate):
                selected = device
                rate = requested_rate
                break
        else:
            rate = round(selected.default_sample_rate)
    return ResolvedDevice(index=selected.index, name=selected.name, sample_rate=rate)


def _supports_rate(
    device: AudioDevice,
    direction: Literal["input", "output"],
    sample_rate: int,
) -> bool:
    channels = (
        device.max_input_channels
        if direction == "input"
        else device.max_output_channels
    )
    try:
        sd.check_input_settings(
            device=device.index,
            channels=min(1, channels),
            dtype="int16",
            samplerate=sample_rate,
        ) if direction == "input" else sd.check_output_settings(
            device=device.index,
            channels=min(1, channels),
            dtype="int16",
            samplerate=sample_rate,
        )
    except sd.PortAudioError:
        return False
    return True


def _mono_int16(block: np.ndarray) -> np.ndarray:
    if block.ndim == 2:
        block = block.astype(np.float64, copy=False).mean(axis=1)
    return np.asarray(block, dtype=np.int16)


def _rms(block: np.ndarray) -> float:
    values = block.astype(np.float32, copy=False) / 32768.0
    return float(np.sqrt(np.mean(values * values) + 1e-12))


def pcm16_to_wav(samples: np.ndarray, sample_rate: int) -> bytes:
    """Encode mono signed PCM16 samples as a canonical WAV file."""

    pcm = np.asarray(samples, dtype="<i2").reshape(-1)
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return output.getvalue()


def recording_from_wav(path: Path) -> Recording:
    """Read one mono PCM16 WAV for offline diagnostics and tests."""

    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                raise AudioDeviceError(f"{path} must be mono 16-bit PCM WAV.")
            sample_rate = wav.getframerate()
            frames = wav.readframes(wav.getnframes())
    except (OSError, wave.Error) as exc:
        raise AudioDeviceError(f"Cannot read WAV {path}: {exc}") from exc
    samples = np.frombuffer(frames, dtype="<i2").copy()
    if not samples.size:
        raise AudioDeviceError(f"WAV has no samples: {path}")
    return Recording(
        samples=samples,
        sample_rate=sample_rate,
        duration_seconds=len(samples) / sample_rate,
    )


def resample_pcm16(
    samples: np.ndarray, source_rate: int, target_rate: int
) -> np.ndarray:
    """Resample a complete mono PCM16 buffer with a bounded anti-alias window."""

    pcm = np.asarray(samples, dtype=np.int16).reshape(-1)
    if source_rate == target_rate or pcm.size == 0:
        return pcm.copy()
    source = pcm.astype(np.float64) / 32768.0
    target_length = max(1, round(len(source) * target_rate / source_rate))
    source_positions = np.linspace(
        0, len(source) - 1, num=len(source), dtype=np.float64
    )
    target_positions = np.linspace(
        0, len(source) - 1, num=target_length, dtype=np.float64
    )
    if target_rate < source_rate:
        window = max(1, math.ceil(source_rate / target_rate))
        if window > 1:
            kernel = np.ones(window, dtype=np.float64) / window
            source = np.convolve(source, kernel, mode="same")
    values = np.interp(target_positions, source_positions, source)
    return np.clip(np.rint(values * 32767.0), -32768, 32767).astype(np.int16)


class AudioRecorder:
    """Record one endpointed utterance from a Bluetooth microphone."""

    def __init__(
        self,
        config: AudioConfig,
        *,
        turn_detector: PipecatTurnDetector | None = None,
    ):
        self.config = config
        self.turn_detector = turn_detector
        self.device = resolve_device(
            config.input_name,
            "input",
            config.input_sample_rate,
        )

    def record(self) -> Recording:
        self._refresh_device()
        if self.config.capture_mode == "manual":
            return self._record_manual()
        return self._record_auto()

    def _refresh_device(self) -> None:
        """Re-resolve the endpoint before each attempt.

        A Bluetooth reconnect can renumber endpoints, so the index is resolved
        again every round. PortAudio itself is only re-enumerated when the name
        no longer resolves: calling ``_terminate``/``_initialize`` every three
        seconds leaves the WDM-KS host in a state where ``start`` keeps failing
        until the process restarts.
        """

        try:
            self.device = resolve_device(
                self.config.input_name,
                "input",
                self.config.input_sample_rate,
            )
            return
        except AudioDeviceError:
            logger.info("Input endpoint not listed; re-enumerating PortAudio")

        terminate = getattr(sd, "_terminate", None)
        initialize = getattr(sd, "_initialize", None)
        if callable(terminate) and callable(initialize):
            try:
                terminate()
                initialize()
            except Exception:  # re-enumeration is best effort
                logger.debug("PortAudio re-enumeration failed", exc_info=True)
        self.device = resolve_device(
            self.config.input_name,
            "input",
            self.config.input_sample_rate,
        )

    def _record_manual(self) -> Recording:
        stop = threading.Event()

        def wait_for_enter() -> None:
            input("Press Enter to stop recording...\n")
            stop.set()

        threading.Thread(
            target=wait_for_enter, name="dsh-voice-stop", daemon=True
        ).start()
        blocks: list[np.ndarray] = []
        frames = max(1, int(self.device.sample_rate * self.config.block_ms / 1000))
        with QueuedInputStream(
            device=self.device.index,
            samplerate=self.device.sample_rate,
            blocksize=frames,
        ) as stream:
            print(f"Recording from {self.device.name} ...", file=sys.stderr)
            while not stop.is_set():
                block, overflowed = stream.read(timeout=0.5)
                if overflowed:
                    print("Audio input overflow; a block was dropped.", file=sys.stderr)
                blocks.append(block)
        return self._recording_from_blocks(blocks)

    def _record_auto(self) -> Recording:
        frames = max(1, int(self.device.sample_rate * self.config.block_ms / 1000))
        min_speech_blocks = max(
            1,
            int(self.config.min_speech_ms / self.config.block_ms),
        )
        max_blocks = max(
            1,
            int(self.config.max_utterance_seconds * 1000 / self.config.block_ms),
        )
        pre_roll_blocks = max(
            0,
            int(self.config.pre_roll_ms / self.config.block_ms),
        )
        pre_roll: deque[np.ndarray] = deque(maxlen=pre_roll_blocks)
        collected: list[np.ndarray] = []
        noise_floor = self.config.vad_threshold / 3
        speech_hits = 0
        silent_run = 0
        speaking = False
        endpoint_prediction: TurnPrediction | None = None
        endpoint_silence_ms = 0
        fallback_silence_blocks = max(
            1,
            int(
                (
                    self.turn_detector.config.fallback_silence_ms
                    if self.turn_detector
                    else self.config.silence_ms
                )
                / self.config.block_ms
            ),
        )

        with QueuedInputStream(
            device=self.device.index,
            samplerate=self.device.sample_rate,
            blocksize=frames,
        ) as stream:
            print(f"Listening on {self.device.name} ...", file=sys.stderr)
            while True:
                block, overflowed = stream.read()
                if overflowed:
                    print("Audio input overflow; continuing.", file=sys.stderr)
                mono = block
                level = _rms(mono)
                threshold = max(self.config.vad_threshold, noise_floor * 3.0)
                voiced = level >= threshold

                if not speaking:
                    if not voiced:
                        noise_floor = noise_floor * 0.95 + level * 0.05
                    speech_hits = speech_hits + 1 if voiced else 0
                    if pre_roll_blocks:
                        pre_roll.append(mono)
                    if speech_hits >= 3:
                        speaking = True
                        collected.extend(pre_roll)
                        pre_roll.clear()
                        silent_run = 0
                    continue

                collected.append(mono)
                if voiced:
                    silent_run = 0
                else:
                    silent_run += 1
                silence_ms = silent_run * self.config.block_ms
                if self.turn_detector is not None:
                    if (
                        silence_ms >= self.turn_detector.config.probe_after_ms
                        and self.turn_detector.should_probe()
                    ):
                        samples = np.concatenate(collected)
                        prediction = self.turn_detector.predict(
                            samples,
                            self.device.sample_rate,
                        )
                        if prediction is not None:
                            endpoint_silence_ms = silence_ms
                            if (
                                prediction.probability
                                >= self.turn_detector.threshold()
                                and silence_ms
                                >= self.turn_detector.config.complete_after_silence_ms
                            ):
                                endpoint_prediction = prediction
                                break
                    if silence_ms >= self.turn_detector.max_wait_ms():
                        break
                elif silent_run >= fallback_silence_blocks:
                    break
                if len(collected) >= max_blocks:
                    break

        speech_blocks = len(collected) - silent_run
        if not speaking or speech_blocks < min_speech_blocks:
            raise NoSpeechError(
                "No speech was detected. Try again or lower vad_threshold."
            )
        return self._recording_from_blocks(
            collected,
            endpoint_prediction=endpoint_prediction,
            endpoint_silence_ms=endpoint_silence_ms,
        )

    def listen_for_barge_in(
        self,
        playback_active: threading.Event,
        *,
        on_speech_start: Callable[[], None],
    ) -> Recording | None:
        """Listen during playback and capture the utterance that interrupted it."""

        if self.config.capture_mode == "manual":
            return None
        frames = max(1, int(self.device.sample_rate * self.config.block_ms / 1000))
        min_speech_blocks = max(
            1,
            int(self.config.min_speech_ms / self.config.block_ms),
        )
        trigger_blocks = max(
            2,
            math.ceil(self.config.barge_in_speech_ms / self.config.block_ms),
        )
        grace_blocks = max(
            0,
            math.ceil(self.config.barge_in_grace_ms / self.config.block_ms),
        )
        pre_roll_blocks = max(
            0,
            int(self.config.pre_roll_ms / self.config.block_ms),
        )
        max_speech_blocks = max(
            1,
            int(self.config.max_utterance_seconds * 1000 / self.config.block_ms),
        )
        pre_roll: deque[np.ndarray] = deque(maxlen=pre_roll_blocks)
        collected: list[np.ndarray] = []
        noise_floor = self.config.barge_in_threshold / 2
        speech_hits = 0
        silent_run = 0
        speaking = False
        elapsed_blocks = 0
        speech_blocks = 0
        consecutive_timeouts = 0
        endpoint_prediction: TurnPrediction | None = None
        endpoint_silence_ms = 0
        fallback_silence_blocks = max(
            1,
            int(
                (
                    self.turn_detector.config.fallback_silence_ms
                    if self.turn_detector
                    else self.config.silence_ms
                )
                / self.config.block_ms
            ),
        )

        with QueuedInputStream(
            device=self.device.index,
            samplerate=self.device.sample_rate,
            blocksize=frames,
        ) as stream:
            while True:
                if not speaking and not playback_active.is_set():
                    return None
                try:
                    block, overflowed = stream.read(timeout=1.0)
                except AudioDeviceError:
                    if not speaking and not playback_active.is_set():
                        return None
                    consecutive_timeouts += 1
                    if consecutive_timeouts < 3:
                        logger.debug("Bluetooth input paused during playback; retrying")
                        continue
                    raise
                consecutive_timeouts = 0
                if overflowed:
                    print("Audio input overflow; continuing.", file=sys.stderr)
                elapsed_blocks += 1
                level = _rms(block)
                threshold = max(
                    self.config.barge_in_threshold,
                    noise_floor * 2.5,
                )
                voiced = level >= threshold

                if not speaking and elapsed_blocks <= grace_blocks:
                    if not voiced:
                        noise_floor = noise_floor * 0.95 + level * 0.05
                    if pre_roll_blocks:
                        pre_roll.append(block)
                    continue

                if not speaking:
                    if not voiced:
                        noise_floor = noise_floor * 0.95 + level * 0.05
                        speech_hits = 0
                    else:
                        speech_hits += 1
                    if pre_roll_blocks:
                        pre_roll.append(block)
                    if speech_hits < trigger_blocks:
                        continue
                    speaking = True
                    on_speech_start()
                    collected.extend(pre_roll)
                    pre_roll.clear()
                    silent_run = 0
                    speech_blocks = speech_hits
                    continue

                collected.append(block)
                speech_blocks = speech_blocks + 1 if voiced else speech_blocks
                if voiced:
                    silent_run = 0
                else:
                    silent_run += 1
                if self.turn_detector is not None:
                    silence_ms = silent_run * self.config.block_ms
                    if (
                        silence_ms >= self.turn_detector.config.probe_after_ms
                        and self.turn_detector.should_probe()
                    ):
                        samples = np.concatenate(collected)
                        prediction = self.turn_detector.predict(
                            samples,
                            self.device.sample_rate,
                        )
                        if prediction is not None:
                            endpoint_silence_ms = silence_ms
                            if (
                                prediction.probability
                                >= self.turn_detector.threshold()
                                and silence_ms
                                >= self.turn_detector.config.complete_after_silence_ms
                            ):
                                endpoint_prediction = prediction
                                break
                    if silence_ms >= self.turn_detector.max_wait_ms():
                        break
                elif silent_run >= fallback_silence_blocks:
                    break
                if speech_blocks >= max_speech_blocks:
                    break

        if not speaking or speech_blocks < min_speech_blocks:
            raise NoSpeechError("Barge-in speech was too short to transcribe.")
        return self._recording_from_blocks(
            collected,
            endpoint_prediction=endpoint_prediction,
            endpoint_silence_ms=endpoint_silence_ms,
        )

    def _recording_from_blocks(
        self,
        blocks: Iterable[np.ndarray],
        *,
        endpoint_prediction: TurnPrediction | None = None,
        endpoint_silence_ms: int = 0,
    ) -> Recording:
        if not blocks:
            raise NoSpeechError("The microphone returned no audio.")
        samples = np.concatenate(list(blocks)).astype(np.int16, copy=False)
        duration = len(samples) / self.device.sample_rate
        if duration < self.config.min_speech_ms / 1000:
            raise NoSpeechError("The recording is too short.")
        return Recording(
            samples=samples,
            sample_rate=self.device.sample_rate,
            duration_seconds=duration,
            endpoint_probability=(
                endpoint_prediction.probability
                if endpoint_prediction is not None
                else None
            ),
            endpoint_silence_ms=(
                endpoint_silence_ms if endpoint_prediction is not None else None
            ),
            endpoint_model=(
                endpoint_prediction.model
                if endpoint_prediction is not None
                else None
            ),
        )


class AudioPlayer:
    """Stream PCM16 audio to a Bluetooth output endpoint."""

    def __init__(self, config: AudioConfig):
        self.config = config
        self.device = _resolve_output_device(config)
        self._playback_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._active_output: CallbackOutput | None = None

    def stop_playback(self) -> None:
        """Stop the current response immediately and discard queued audio."""

        with self._playback_lock:
            self._stop_event.set()
            if self._active_output is not None:
                self._active_output.stop()

    def play_pcm_stream(
        self,
        chunks: Iterable[bytes],
        *,
        source_rate: int = 24_000,
    ) -> bool:
        """Resample and play an iterable of raw signed PCM16 chunks."""

        stop_event = threading.Event()
        with self._playback_lock:
            self._stop_event = stop_event
        resampler = StreamingPCM16Resampler(source_rate, self.device.sample_rate)
        try:
            with CallbackOutput(
                device=self.device.index,
                samplerate=self.device.sample_rate,
                blocksize=max(
                    1, int(self.device.sample_rate * self.config.block_ms / 1000)
                ),
                max_buffer_samples=self.device.sample_rate * 2,
            ) as stream:
                with self._playback_lock:
                    self._active_output = stream
                    if stop_event.is_set():
                        stream.stop()
                for chunk in chunks:
                    if stop_event.is_set():
                        break
                    output = resampler.process(chunk)
                    if output.size:
                        stream.write(_apply_gain(output, self.config.playback_gain))
                if not stop_event.is_set():
                    tail = resampler.flush()
                    if tail.size:
                        stream.write(_apply_gain(tail, self.config.playback_gain))
                else:
                    stream.stop()
        finally:
            with self._playback_lock:
                self._active_output = None
        return not stop_event.is_set()

    def play_tone(self, seconds: float = 0.35, frequency: float = 440.0) -> None:
        """Play a short test tone without changing the configured output endpoint."""

        count = max(1, int(self.device.sample_rate * seconds))
        times = np.arange(count, dtype=np.float64) / self.device.sample_rate
        samples = np.sin(2 * np.pi * frequency * times) * 0.15
        pcm = np.clip(samples * 32767, -32768, 32767).astype(np.int16)
        with CallbackOutput(
            device=self.device.index,
            samplerate=self.device.sample_rate,
            blocksize=max(
                1, int(self.device.sample_rate * self.config.block_ms / 1000)
            ),
            max_buffer_samples=self.device.sample_rate * 2,
        ) as stream:
            stream.write(pcm)


def _apply_gain(samples: np.ndarray, gain: float) -> np.ndarray:
    if gain == 1:
        return samples.astype(np.int16, copy=False)
    scaled = samples.astype(np.float32) * gain
    return np.clip(np.rint(scaled), -32768, 32767).astype(np.int16)


def _resolve_output_device(config: AudioConfig) -> ResolvedDevice:
    selector = config.output_name or config.input_name
    device = resolve_device(selector, "output", config.output_sample_rate)
    if config.output_sample_rate:
        return device
    if _supports_rate(
        AudioDevice(
            index=device.index,
            name=device.name,
            host_api=-1,
            max_input_channels=0,
            max_output_channels=1,
            default_sample_rate=float(device.sample_rate),
        ),
        "output",
        24_000,
    ):
        return ResolvedDevice(device.index, device.name, 24_000)
    return device


class StreamingPCM16Resampler:
    """Stateful linear PCM16 resampler for byte-oriented TTS streams."""

    def __init__(self, source_rate: int, target_rate: int):
        if source_rate <= 0 or target_rate <= 0:
            raise ValueError("sample rates must be positive")
        self.source_rate = source_rate
        self.target_rate = target_rate
        self._step = source_rate / target_rate
        self._buffer = np.empty(0, dtype=np.float64)
        self._position = 0.0
        self._odd_byte: bytes | None = None
        self._filter_window = (
            max(2, math.ceil(self._step)) if target_rate < source_rate else 0
        )
        self._filter_history = np.empty(0, dtype=np.float64)

    def process(self, chunk: bytes) -> np.ndarray:
        if not chunk:
            return np.empty(0, dtype=np.int16)
        if self.source_rate == self.target_rate:
            return _pcm_bytes_to_int16(chunk)
        data = chunk if self._odd_byte is None else self._odd_byte + chunk
        if len(data) % 2:
            self._odd_byte = data[-1:]
            data = data[:-1]
        else:
            self._odd_byte = None
        values = np.frombuffer(data, dtype="<i2").astype(np.float64) / 32768.0
        if self._filter_window:
            combined = np.concatenate((self._filter_history, values))
            if combined.size < self._filter_window:
                self._filter_history = combined
                return np.empty(0, dtype=np.int16)
            kernel = (
                np.ones(self._filter_window, dtype=np.float64) / self._filter_window
            )
            values = np.convolve(combined, kernel, mode="valid")
            self._filter_history = combined[-(self._filter_window - 1) :]
        self._buffer = np.concatenate((self._buffer, values))
        return self._produce(final=False)

    def flush(self) -> np.ndarray:
        self._odd_byte = None
        return self._produce(final=True)

    def _produce(self, *, final: bool) -> np.ndarray:
        if self._buffer.size == 0:
            return np.empty(0, dtype=np.int16)
        output: list[float] = []
        limit = self._buffer.size - 1
        while self._position <= limit:
            left = math.floor(self._position)
            fraction = self._position - left
            if left == limit:
                value = self._buffer[left]
            else:
                value = (
                    self._buffer[left]
                    + (self._buffer[left + 1] - self._buffer[left]) * fraction
                )
            output.append(value)
            self._position += self._step

        if output:
            discard = max(0, math.floor(self._position) - 1)
            discard = min(discard, self._buffer.size)
            self._buffer = self._buffer[discard:]
            self._position -= discard
        if final and self._buffer.size:
            output.append(float(self._buffer[-1]))
            self._buffer = np.empty(0, dtype=np.float64)
            self._position = 0.0
        if not output:
            return np.empty(0, dtype=np.int16)
        values = np.asarray(output, dtype=np.float64)
        return np.clip(np.rint(values * 32767), -32768, 32767).astype(np.int16)


def _pcm_bytes_to_int16(chunk: bytes) -> np.ndarray:
    if len(chunk) % 2:
        chunk = chunk[:-1]
    return np.frombuffer(chunk, dtype="<i2").copy()


def iter_pcm16_from_wav(wav_bytes: bytes, chunk_bytes: int = 4800) -> Iterator[bytes]:
    """Read raw PCM from an in-memory WAV, useful for fixtures and tests."""

    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            raise ValueError("expected mono PCM16 WAV")
        while chunk := wav.readframes(chunk_bytes // 2):
            yield chunk
