"""HTTP gateway for ESP32 microphone/speaker clients.

The first protocol version is intentionally small:

    POST /v1/utterance
    Authorization: Bearer <DSH_ESP32_TOKEN>
    X-Device-Id: esp32-living-room
    Content-Type: audio/wav

The body is a mono PCM16 WAV utterance. The response contains transcript,
assistant text, speaker context, and base64-encoded 24 kHz PCM16 audio.
"""

from __future__ import annotations

import argparse
import base64
import io
import logging
import os
import threading
import wave
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from dsh_voice.audio import Recording
from dsh_voice.config import AppConfig, load_config, load_dotenv
from dsh_voice.orchestrator import VoiceAssistant

logger = logging.getLogger("dsh-esp32-gateway")


class NetworkRecorder:
    """Placeholder recorder: ESP32 supplies audio, so no local microphone is opened."""

    turn_detector = None

    def record(self) -> Recording:
        raise RuntimeError("ESP32 gateway never records from a local microphone")


class BufferSpeaker:
    """Collect TTS PCM chunks instead of opening a local speaker."""

    def __init__(self) -> None:
        self._chunks: list[bytes] = []

    def play_pcm_stream(self, chunks: Any, *, source_rate: int = 24_000) -> None:
        self._chunks = [bytes(chunk) for chunk in chunks]

    def stop_playback(self) -> None:
        return

    def take_pcm(self) -> tuple[bytes, int]:
        return b"".join(self._chunks), 24_000


@dataclass
class GatewaySettings:
    token: str
    host: str = "0.0.0.0"
    port: int = 8780
    max_wav_bytes: int = 8 * 1024 * 1024

    @classmethod
    def from_environment(cls) -> GatewaySettings:
        dotenv = load_dotenv(Path.cwd() / ".env")
        def env(key: str, default: str) -> str:
            return os.environ.get(key, dotenv.get(key, default))
        return cls(
            token=env("DSH_ESP32_TOKEN", "").strip(),
            host=env("DSH_ESP32_HOST", "0.0.0.0"),
            port=int(env("DSH_ESP32_PORT", "8780")),
            max_wav_bytes=int(env("DSH_ESP32_MAX_WAV_BYTES", str(8 * 1024 * 1024))),
        )


class GatewayAssistant:
    """Lazily own one DSH voice pipeline and serialize ESP32 turns."""

    def __init__(self, config: AppConfig):
        self._lock = threading.Lock()
        self._speaker = BufferSpeaker()
        self._assistant = VoiceAssistant(
            config,
            recorder=NetworkRecorder(),
            speaker=self._speaker,
        )

    def process(self, wav_bytes: bytes, *, device_id: str) -> dict[str, Any]:
        recording = recording_from_wav_bytes(wav_bytes)
        with self._lock:
            self._speaker.take_pcm()
            transcript, response = self._assistant.handle_recording(recording)
            observation = self._assistant.last_observation
            pcm, sample_rate = self._speaker.take_pcm()
        return {
            "device_id": device_id,
            "transcript": transcript,
            "response": response,
            "audio_format": "pcm_s16le",
            "audio_sample_rate": sample_rate,
            "audio_channels": 1,
            "audio_pcm_b64": base64.b64encode(pcm).decode("ascii"),
            "speech": observation.context_payload() if observation else {},
            "speaker_id": observation.speaker_id if observation else None,
        }

    def close(self) -> None:
        self._speaker.stop_playback()
        self._assistant.close()


def recording_from_wav_bytes(wav_bytes: bytes) -> Recording:
    """Decode one PCM16 WAV body into the gateway's Recording type."""

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            channels = wav.getnchannels()
            sample_rate = wav.getframerate()
            width = wav.getsampwidth()
            frames = wav.readframes(wav.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError("request body must be a valid WAV file") from exc
    if width != 2 or channels not in {1, 2} or sample_rate <= 0:
        raise ValueError("WAV must be mono/stereo PCM16 with a positive sample rate")
    samples = np.frombuffer(frames, dtype="<i2")
    if channels == 2:
        samples = samples.reshape(-1, 2).mean(axis=1).astype("<i2")
    if samples.size == 0:
        raise ValueError("WAV contains no audio samples")
    return Recording(
        samples=samples,
        sample_rate=sample_rate,
        duration_seconds=samples.size / sample_rate,
    )


def create_app(
    *,
    config_path: str | Path | None = None,
    settings: GatewaySettings | None = None,
    assistant_factory: Any | None = None,
) -> FastAPI:
    gateway_settings = settings or GatewaySettings.from_environment()
    config = load_config(config_path)
    assistant = (
        assistant_factory(config)
        if assistant_factory is not None
        else GatewayAssistant(config)
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            assistant.close()

    app = FastAPI(
        title="DSH Voice ESP32 Gateway",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = gateway_settings
    app.state.assistant = assistant

    def authorize(authorization: str | None) -> None:
        expected = gateway_settings.token
        if not expected:
            raise HTTPException(
                status_code=503,
                detail="DSH_ESP32_TOKEN is not configured",
            )
        if authorization != f"Bearer {expected}":
            raise HTTPException(status_code=401, detail="invalid device token")

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "dsh-esp32-gateway",
            "audio_input": "audio/wav PCM16",
            "audio_output": "24 kHz mono PCM16 base64",
            "token_configured": bool(gateway_settings.token),
        }

    @app.post("/v1/utterance")
    async def utterance(
        request: Request,
        authorization: str | None = Header(default=None),
        x_device_id: str | None = Header(default=None),
    ) -> JSONResponse:
        authorize(authorization)
        body = await request.body()
        if len(body) > gateway_settings.max_wav_bytes:
            raise HTTPException(status_code=413, detail="WAV body is too large")
        device_id = (x_device_id or "esp32-unknown").strip()
        try:
            result = await run_in_threadpool(
                assistant.process,
                body,
                device_id=device_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("ESP32 utterance failed")
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return JSONResponse(result)

    return app

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--max-wav-bytes", type=int, default=None)
    args = parser.parse_args()
    settings = GatewaySettings.from_environment()
    if args.host is not None:
        settings.host = args.host
    if args.port is not None:
        settings.port = args.port
    if args.token is not None:
        settings.token = args.token
    if args.max_wav_bytes is not None:
        settings.max_wav_bytes = args.max_wav_bytes
    app = create_app(
        config_path=args.config,
        settings=settings,
    )
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
