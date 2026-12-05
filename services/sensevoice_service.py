"""Local SenseVoice ASR, language, emotion, and audio-event service."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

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
    def __init__(self, model_name: str, language: str, device: str):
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
        return parsed

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "model": self.model_name,
            "device": self.device,
            "language": self.language,
        }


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
    args = parser.parse_args()
    Path(args.model_cache).mkdir(parents=True, exist_ok=True)
    os.environ["MODELSCOPE_CACHE"] = args.model_cache
    os.environ["HF_HOME"] = str(Path(args.model_cache).parent / "huggingface")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    engine = SenseVoiceEngine(args.model, args.language, args.device)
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
