"""Local SenseVoice ASR, language, emotion, and audio-event service."""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import re
import sys
import tempfile
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dsh_voice.speaker_profiles import SpeakerProfileStore

logger = logging.getLogger("dsh-sensevoice-service")

_TAG = re.compile(r"<\|([^|>]+)\|>")
_LANGUAGES = {"zh", "yue", "en", "ja", "ko", "nospeech"}
_EMOTIONS = {
    "happy",
    "sad",
    "angry",
    "neutral",
    "fearful",
    "disgusted",
    "surprised",
    "emo_unknown",
}
_EVENTS = {
    "bgm",
    "speech",
    "applause",
    "laughter",
    "cry",
    "sneeze",
    "breath",
    "cough",
}


def parse_sensevoice_result(raw: str) -> dict[str, Any]:
    """Extract tags and remove them from the user-visible transcript."""

    tags = [tag.strip() for tag in _TAG.findall(raw)]
    language = next(
        (tag.casefold() for tag in tags if tag.casefold() in _LANGUAGES),
        None,
    )
    emotion = next(
        (tag.casefold() for tag in tags if tag.casefold() in _EMOTIONS),
        None,
    )
    events = [
        tag
        for tag in tags
        if tag.casefold() in _EVENTS and tag.casefold() != "speech"
    ]
    text = _TAG.sub("", raw).strip()
    return {
        "text": text,
        "raw_text": raw,
        "language": language,
        "emotion": emotion,
        "events": events,
    }


class SenseVoiceEngine:
    def __init__(
        self,
        model_name: str,
        language: str,
        device: str,
        *,
        speaker_model: Path | None = None,
        speaker_database: Path | None = None,
        speaker_threshold: float = 0.6,
        speaker_initial_ttl_days: int = 3,
    ):
        from funasr import AutoModel

        self.model_name = model_name
        self.language = language
        self.device = device
        self._lock = threading.RLock()
        self._model = AutoModel(
            model=model_name,
            trust_remote_code=False,
            device=device,
            disable_update=True,
        )
        self._speaker = (
            SpeakerEngine(
                speaker_model,
                speaker_database,
                threshold=speaker_threshold,
                initial_ttl_days=speaker_initial_ttl_days,
            )
            if speaker_model is not None
            and speaker_database is not None
            and speaker_model.is_file()
            else None
        )
        if self._speaker is None and speaker_model is not None:
            logger.warning("Speaker model unavailable: %s", speaker_model)

    def transcribe(self, wav_bytes: bytes, *, language: str | None = None) -> dict[str, Any]:
        if not wav_bytes:
            raise ValueError("wav audio must not be empty")
        with self._lock:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                suffix=".wav",
                prefix="dsh-sensevoice-",
                delete=False,
            ) as handle:
                handle.write(wav_bytes)
                path = Path(handle.name)
            try:
                result = self._model.generate(
                    input=str(path),
                    cache={},
                    language=language or self.language,
                    use_itn=True,
                    ban_emo_unk=False,
                )
            finally:
                path.unlink(missing_ok=True)

        raw = "\n".join(
            str(item.get("text", ""))
            for item in result
            if isinstance(item, dict)
        ).strip()
        parsed = parse_sensevoice_result(raw)
        if not parsed["text"]:
            raise ValueError("SenseVoice returned no transcript")
        if self._speaker is not None:
            try:
                parsed.update(self._speaker.identify(wav_bytes))
            except Exception as exc:  # noqa: BLE001 - ASR must survive speaker failure
                logger.warning("Speaker identification failed: %s", exc)
                parsed["speaker_error"] = str(exc)
        return parsed

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "model": self.model_name,
            "device": self.device,
            "language": self.language,
            "speaker_enabled": self._speaker is not None,
        }


class SpeakerEngine:
    """CPU speaker embedding and profile matching for one WAV utterance."""

    def __init__(
        self,
        model_path: Path,
        database_path: Path,
        *,
        threshold: float,
        initial_ttl_days: int,
    ):
        import sherpa_onnx

        self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(model_path),
                num_threads=1,
                provider="cpu",
            )
        )
        self._profiles = SpeakerProfileStore(
            database_path,
            threshold=threshold,
            initial_ttl_days=initial_ttl_days,
        )
        self._lock = threading.RLock()

    def identify(self, wav_bytes: bytes) -> dict[str, Any]:
        samples, sample_rate = _read_wav(wav_bytes)
        with self._lock:
            stream = self._extractor.create_stream()
            stream.accept_waveform(sample_rate, samples)
            stream.input_finished()
            if not self._extractor.is_ready(stream):
                raise ValueError("speaker embedding extractor is not ready")
            embedding = np.asarray(self._extractor.compute(stream), dtype=np.float32)
            match = self._profiles.identify_or_create(embedding)
        return {
            "speaker_id": match.profile_id,
            "speaker_similarity": match.similarity,
            "speaker_is_new": match.is_new,
            "speaker_observations": match.observations,
            "speaker_distinct_days": match.distinct_days,
            "speaker_retention_days": match.retention_days,
            "speaker_expires_at_ms": match.expires_at_ms,
        }


def _read_wav(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        channels = wav.getnchannels()
        sample_rate = wav.getframerate()
        width = wav.getsampwidth()
        frames = wav.readframes(wav.getnframes())
    if width != 2:
        raise ValueError("speaker input must be PCM16 WAV")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, sample_rate


class Handler(BaseHTTPRequestHandler):
    engine: SenseVoiceEngine

    def do_GET(self) -> None:
        if self.path != "/health":
            self._json(404, {"error": "not found"})
            return
        self._json(200, self.engine.health())

    def do_POST(self) -> None:
        if self.path != "/transcribe":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("content-length", "0"))
            wav_bytes = self.rfile.read(length)
            result = self.engine.transcribe(
                wav_bytes,
                language=self.headers.get("x-sensevoice-language"),
            )
            self._json(200, result)
        except Exception as exc:
            logger.exception("Transcription failed")
            self._json(500, {"error": str(exc)})

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--model", default="iic/SenseVoiceSmall")
    parser.add_argument("--model-cache", default="E:/dsharness/models")
    parser.add_argument("--language", default="auto")
    parser.add_argument("--device", default="cpu")
    parser.add_argument(
        "--speaker-model",
        type=Path,
        default=Path("E:/dsharness/models/wespeaker_zh_cnceleb_resnet34.onnx"),
    )
    parser.add_argument(
        "--speaker-db",
        type=Path,
        default=Path("data/speakers/profiles.sqlite"),
    )
    parser.add_argument("--speaker-threshold", type=float, default=0.6)
    parser.add_argument("--speaker-initial-ttl-days", type=int, default=3)
    args = parser.parse_args()
    Path(args.model_cache).mkdir(parents=True, exist_ok=True)
    os.environ["MODELSCOPE_CACHE"] = args.model_cache
    os.environ["HF_HOME"] = str(Path(args.model_cache).parent / "huggingface")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    engine = SenseVoiceEngine(
        args.model,
        args.language,
        args.device,
        speaker_model=args.speaker_model,
        speaker_database=args.speaker_db,
        speaker_threshold=args.speaker_threshold,
        speaker_initial_ttl_days=args.speaker_initial_ttl_days,
    )
    builder = type("BoundHandler", (Handler,), {"engine": engine})
    server = ThreadingHTTPServer((args.host, args.port), builder)
    logger.info("Listening on http://%s:%d", args.host, args.port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
