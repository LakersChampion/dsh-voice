"""Local Pipecat smart-turn and embedding service for the Python 3.13 gateway."""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import (
    LocalSmartTurnAnalyzerV3,
)
from pipecat_resampler import Resampler

logger = logging.getLogger("dsh-pipecat-service")


class PipecatEngine:
    def __init__(self, embedding_model: str, embedding_cache: Path):
        self._lock = threading.RLock()
        self._embedding_lock = threading.RLock()
        self._turn = LocalSmartTurnAnalyzerV3(
            sample_rate=16_000,
            params=SmartTurnParams(
                stop_secs=3.0,
                pre_speech_ms=500,
                max_duration_secs=8.0,
            ),
        )
        self._resamplers: dict[int, Resampler] = {}
        self._embedding_model_name = embedding_model
        self._embedding_cache = embedding_cache
        self._embedding: Any | None = None
        self._embedding_error: str | None = None

    def turn(self, pcm: bytes, sample_rate: int) -> dict[str, Any]:
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        samples = np.frombuffer(pcm, dtype="<i2")
        if samples.size == 0:
            raise ValueError("pcm must not be empty")
        if sample_rate != 16_000:
            with self._lock:
                resampler = self._resamplers.get(sample_rate)
                if resampler is None:
                    resampler = Resampler(sample_rate, 16_000)
                    self._resamplers[sample_rate] = resampler
                samples = np.frombuffer(
                    resampler.resample(samples),
                    dtype=np.int16,
                )
        audio = samples.astype(np.float32) / 32768.0
        with self._lock:
            result = self._turn._predict_endpoint(audio)
        return {
            "complete": bool(result["prediction"]),
            "probability": float(result["probability"]),
            "model": "pipecat-smart-turn-v3.2",
        }

    def embed(self, texts: list[str], model: str | None = None) -> dict[str, Any]:
        if not texts:
            return {"vectors": [], "model": model or self._embedding_model_name}
        if any(not isinstance(text, str) or not text.strip() for text in texts):
            raise ValueError("texts must contain non-empty strings")
        requested_model = model or self._embedding_model_name
        if requested_model != self._embedding_model_name:
            raise ValueError("embedding model does not match service configuration")
        with self._embedding_lock:
            embedding = self._get_embedding()
            vectors = [vector.tolist() for vector in embedding.embed(texts)]
        return {"vectors": vectors, "model": requested_model}

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "turn_model": "pipecat-smart-turn-v3.2",
            "embedding_model": self._embedding_model_name,
            "embedding_loaded": self._embedding is not None,
            "embedding_error": self._embedding_error,
        }

    def _get_embedding(self) -> Any:
        if self._embedding is not None:
            return self._embedding
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            self._embedding_error = (
                "fastembed is not installed; install it in .pipecat-venv"
            )
            raise RuntimeError(self._embedding_error) from exc
        try:
            self._embedding_cache.mkdir(parents=True, exist_ok=True)
            try:
                self._embedding = TextEmbedding(
                    model_name=self._embedding_model_name,
                    cache_dir=str(self._embedding_cache),
                    local_files_only=True,
                )
            except Exception:  # noqa: BLE001 - a cache miss has several backend-specific errors
                # A fresh installation may not have the model in its cache yet.
                previous = os.environ.pop("HF_HUB_OFFLINE", None)
                try:
                    self._embedding = TextEmbedding(
                        model_name=self._embedding_model_name,
                        cache_dir=str(self._embedding_cache),
                        local_files_only=False,
                    )
                finally:
                    if previous is not None:
                        os.environ["HF_HUB_OFFLINE"] = previous
            self._embedding_error = None
            return self._embedding
        except Exception as exc:
            self._embedding_error = str(exc)
            raise


class Handler(BaseHTTPRequestHandler):
    engine: PipecatEngine

    def do_GET(self) -> None:
        if self.path != "/health":
            self._json(404, {"error": "not found"})
            return
        self._json(200, self.engine.health())

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("content-length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/turn":
                pcm = base64.b64decode(payload.get("pcm_b64", ""), validate=True)
                result = self.engine.turn(
                    pcm,
                    int(payload.get("sample_rate", 16_000)),
                )
                self._json(200, result)
                return
            if self.path == "/embed":
                texts = payload.get("texts")
                if not isinstance(texts, list):
                    raise ValueError("texts must be an array")
                result = self.engine.embed(
                    texts,
                    payload.get("model"),
                )
                self._json(200, result)
                return
            self._json(404, {"error": "not found"})
        except Exception as exc:
            logger.exception("Request failed: %s", self.path)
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
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--embedding-model",
        default="BAAI/bge-small-zh-v1.5",
    )
    parser.add_argument(
        "--embedding-cache",
        type=Path,
        default=Path("data/models/fastembed"),
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    builder = type(
        "BoundHandler",
        (Handler,),
        {
            "engine": PipecatEngine(
                args.embedding_model,
                args.embedding_cache,
            )
        },
    )
    server = ThreadingHTTPServer((args.host, args.port), builder)
    logger.info("Listening on http://%s:%d", args.host, args.port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
