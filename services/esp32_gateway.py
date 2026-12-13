"""Full-duplex Xiaozhi AI (78/xiaozhi-esp32) & HTTP voice gateway for DSH Voice.

Supported endpoints on a single port (default 0.0.0.0:8780):
1. Legacy HTTP WAV API (100% backward compatible):
   - GET  /health
   - POST /v1/utterance
2. Official Xiaozhi ESP32 Firmware Protocol (v1 / v2 / v3):
   - GET  /xiaozhi/ota/
   - POST /xiaozhi/ota/
   - POST /xiaozhi/ota/activate
   - WS   /xiaozhi/v1/  (and /xiaozhi/v1)
   - POST /xiaozhi/vision/explain
3. Zero-Hardware Browser Virtual S3-BOX Simulator:
   - GET  /xiaozhi/simulator
4. DSH Plugin & Console Control Plane:
   - GET  /v1/xiaozhi/status
   - GET  /v1/xiaozhi/devices
   - POST /v1/xiaozhi/approve
   - POST /v1/xiaozhi/devices/{device_id}/mcp/call
   - POST /v1/xiaozhi/devices/{device_id}/notify
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import logging
import os
import threading
import time
import uuid
import wave
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from dsh_voice.audio import Recording
from dsh_voice.config import AppConfig, load_config, load_dotenv
from dsh_voice.errors import NoTranscriptError
from dsh_voice.orchestrator import VoiceAssistant, _prediction_from_recording
from dsh_voice.speech_input import SpeechObservation
from dsh_voice.xiaozhi_codec import (
    OpusCodecError,
    XiaozhiAudioStreamCodec,
    XiaozhiAutoEndpointBuffer,
    opus_available,
    opus_version,
    pack_binary_frame,
    unpack_binary_frame,
)
from dsh_voice.xiaozhi_companion import render_companion_html
from dsh_voice.xiaozhi_emotions import (
    XiaozhiEmotionPacket,
    emotion_packet,
    infer_xiaozhi_emotion,
)
from dsh_voice.xiaozhi_hub import (
    XiaozhiHub,
    XiaozhiLiveSession,
    normalize_device_id,
    parse_multipart_vision,
)
from dsh_voice.xiaozhi_simulator import render_xiaozhi_simulator_html

logger = logging.getLogger("dsh-esp32-gateway")


class NetworkRecorder:
    """Placeholder recorder: network clients supply audio, so no local microphone is opened."""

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
        data = b"".join(self._chunks)
        self._chunks = []
        return data, 24_000


@dataclass
class GatewaySettings:
    token: str
    host: str = "0.0.0.0"
    port: int = 8780
    max_wav_bytes: int = 8 * 1024 * 1024
    pairing_mode: str = "auto"
    public_ws_url: str = ""
    public_http_url: str = ""
    frame_pacing_ms: int = 0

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
            pairing_mode=env("DSH_XIAOZHI_PAIRING_MODE", "auto").strip().lower() or "auto",
            public_ws_url=env("DSH_XIAOZHI_PUBLIC_WS_URL", "").strip(),
            public_http_url=env("DSH_XIAOZHI_PUBLIC_HTTP_URL", "").strip(),
            frame_pacing_ms=int(env("DSH_XIAOZHI_FRAME_PACING_MS", "18")),
        )


@dataclass
class StreamingTurnPlan:
    """Prepared reply + emotion + sentence TTS generator ready for streaming over WebSocket."""

    transcript: str
    response: str
    speaker_id: str | None
    observation: SpeechObservation | None
    emotion: XiaozhiEmotionPacket
    tts_segments: Iterator[tuple[str, Any]]


class GatewayAssistant:
    """Own one DSH voice pipeline and serve both HTTP WAV and streaming Xiaozhi turns."""

    def __init__(self, config: AppConfig):
        self._lock = threading.Lock()
        self._speaker = BufferSpeaker()
        self.config = config
        self._assistant = VoiceAssistant(
            config,
            recorder=NetworkRecorder(),
            speaker=self._speaker,
        )

    @property
    def turn_detector(self) -> Any | None:
        return getattr(self._assistant, "turn_detector", None)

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

    def prepare_streaming_turn(
        self,
        recording: Recording,
        *,
        device_id: str,
        device_label: str | None = None,
        on_stt: Callable[[str, SpeechObservation], None] | None = None,
    ) -> StreamingTurnPlan:
        """Run SenseVoice + speaker ID + DSH inside the pipeline lock, returning lazy TTS segments."""

        va = self._assistant
        with self._lock:
            wav = recording.as_wav(16_000)
            if va.config.storage.keep_recordings:
                target = va.config.recordings_path / f"xiaozhi-{int(time.time() * 1000)}.wav"
                target.write_bytes(wav)
            recognized = va.recognizer.transcribe(wav)
            observation = (
                recognized
                if isinstance(recognized, SpeechObservation)
                else SpeechObservation.from_text(str(recognized))
            )
            if (
                observation.speaker_id
                and recording.duration_seconds < va.config.speech_input.speaker_min_seconds
            ):
                observation = replace(
                    observation,
                    speaker_id=None,
                    speaker_similarity=None,
                    speaker_is_new=None,
                )
            va.last_observation = observation
            transcript = va.transcript_processor.process(observation.text)
            if not transcript:
                raise NoTranscriptError("No meaningful speech remained after cleanup.")

            if observation.speaker_id:
                va._identity_events.record_observation(
                    observation.speaker_id,
                    session_id=f"xiaozhi:{device_id}",
                    confidence=observation.speaker_similarity,
                )
            if va.turn_detector is not None:
                va.turn_detector.observe_next_transcript(transcript)
                if recording.endpoint_probability is not None:
                    va.turn_detector.record_endpoint(
                        prediction=_prediction_from_recording(recording),
                        silence_ms=recording.endpoint_silence_ms or 0,
                    )

            va._append_conversation(f"You ({device_label or device_id})", transcript)
            if on_stt is not None:
                on_stt(transcript, observation)

            response = self._ask_dsh_locked(
                observation=observation,
                transcript=transcript,
                device_id=device_id,
                device_label=device_label,
            )
            va._append_conversation("Assistant", response)
            emotion = infer_xiaozhi_emotion(
                response,
                user_emotion=observation.emotion,
                audio_events=observation.events,
            )
            segments_iter = iter(va.tts.tts_segments(response))
            return StreamingTurnPlan(
                transcript=transcript,
                response=response,
                speaker_id=observation.speaker_id,
                observation=observation,
                emotion=emotion,
                tts_segments=segments_iter,
            )

    def prepare_text_turn(
        self,
        text: str,
        *,
        device_id: str,
        device_label: str | None = None,
    ) -> StreamingTurnPlan:
        """Handle wake-word greetings or text prompts from the Web Simulator."""

        cleaned = text.strip()
        if not cleaned:
            raise NoTranscriptError("Empty prompt")
        va = self._assistant
        observation = SpeechObservation.from_text(cleaned)
        with self._lock:
            va._append_conversation(f"You ({device_label or device_id})", cleaned)
            response = self._ask_dsh_locked(
                observation=observation,
                transcript=cleaned,
                device_id=device_id,
                device_label=device_label,
            )
            va._append_conversation("Assistant", response)
            emotion = infer_xiaozhi_emotion(response)
            segments_iter = iter(va.tts.tts_segments(response))
            return StreamingTurnPlan(
                transcript=cleaned,
                response=response,
                speaker_id=None,
                observation=observation,
                emotion=emotion,
                tts_segments=segments_iter,
            )

    def synthesize_pcm(self, text: str) -> bytes:
        cleaned = text.strip()
        if not cleaned:
            return b""
        pieces: list[bytes] = []
        for _seg, chunks in self._assistant.tts.tts_segments(cleaned):
            for chunk in chunks:
                pieces.append(bytes(chunk))
        return b"".join(pieces)

    def _ask_dsh_locked(
        self,
        *,
        observation: SpeechObservation,
        transcript: str,
        device_id: str,
        device_label: str | None,
    ) -> str:
        va = self._assistant
        terminal_tag = (
            f"[Xiaozhi terminal: {device_label} (device_id={device_id})]\n"
            if device_label
            else f"[Xiaozhi terminal: device_id={device_id}]\n"
        )
        enriched_obs = replace(observation, text=transcript)
        ask_for_speaker = getattr(va.agent, "ask_for_speaker", None)
        is_owner_voice = observation.speaker_id in set(
            va.config.identity.owner_speaker_ids
        )
        route_by_speaker = (
            va.config.identity.speaker_routing
            and bool(observation.speaker_id)
            and not is_owner_voice
            and callable(ask_for_speaker)
        )
        if route_by_speaker:
            prompt = terminal_tag + enriched_obs.agent_prompt(speaker_verified=False)
            return str(ask_for_speaker(prompt, speaker_id=observation.speaker_id))
        prompt = terminal_tag + enriched_obs.agent_prompt(
            speaker_verified=True if is_owner_voice else None
        )
        return str(va.agent.ask(prompt))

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


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    return host in {"127.0.0.1", "::1", "localhost", "testclient"}


def _extract_bearer(authorization: str | None) -> str:
    if not authorization:
        return ""
    raw = authorization.strip()
    if raw.lower().startswith("bearer "):
        return raw[7:].strip()
    return raw


def create_app(
    *,
    config_path: str | Path | None = None,
    settings: GatewaySettings | None = None,
    assistant_factory: Any | None = None,
    hub: XiaozhiHub | None = None,
) -> FastAPI:
    gateway_settings = settings or GatewaySettings.from_environment()
    config = load_config(config_path)
    assistant = (
        assistant_factory(config)
        if assistant_factory is not None
        else GatewayAssistant(config)
    )
    xiaozhi_hub = hub or XiaozhiHub(
        data_dir=config.storage.data_dir,
        identity_db_path=(
            config.identity_fusion.database_path
            if config.identity_fusion.enabled
            else None
        ),
        pairing_mode=gateway_settings.pairing_mode,
        public_ws_url=gateway_settings.public_ws_url,
        public_http_url=gateway_settings.public_http_url,
        device_token=gateway_settings.token,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            xiaozhi_hub.close()
            assistant.close()

    app = FastAPI(
        title="DSH Voice × Xiaozhi ESP32 Gateway",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.state.settings = gateway_settings
    app.state.assistant = assistant
    app.state.xiaozhi_hub = xiaozhi_hub

    def authorize(authorization: str | None) -> None:
        expected = gateway_settings.token
        if not expected:
            raise HTTPException(
                status_code=503,
                detail="DSH_ESP32_TOKEN is not configured",
            )
        if authorization != f"Bearer {expected}":
            raise HTTPException(status_code=401, detail="invalid device token")

    def authorize_control(request: Request, authorization: str | None, *, readonly: bool = False) -> None:
        expected = gateway_settings.token
        if not expected:
            return
        if _extract_bearer(authorization) == expected:
            return
        client_host = request.client.host if request.client else None
        if readonly and _is_loopback_host(client_host):
            return
        raise HTTPException(status_code=401, detail="invalid device token")

    def validate_ws_token(websocket: WebSocket) -> bool:
        expected = gateway_settings.token
        if not expected:
            return True
        header_tok = _extract_bearer(websocket.headers.get("authorization"))
        if header_tok == expected:
            return True
        query_tok = (websocket.query_params.get("token") or "").strip()
        return query_tok == expected

    @app.get("/health")
    def health() -> dict[str, Any]:
        fleet = xiaozhi_hub.list_devices_view()
        return {
            "ok": True,
            "service": "dsh-esp32-gateway",
            "version": "0.2.0",
            "protocols": ["http-wav-v1", "xiaozhi-websocket-v1", "xiaozhi-ota-v2", "xiaozhi-mcp"],
            "audio_input": "Opus 16kHz / PCM16 / WAV",
            "audio_output": "Opus 24kHz / PCM16 24kHz",
            "opus_available": opus_available(),
            "opus_version": opus_version(),
            "token_configured": bool(gateway_settings.token),
            "xiaozhi_online_devices": fleet["online_count"],
            "xiaozhi_total_devices": fleet["total_count"],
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

    # ------------------------------------------------------------------
    # Official Xiaozhi OTA Bootstrap & 6-Digit Activation Endpoints
    # ------------------------------------------------------------------

    @app.get("/xiaozhi/ota")
    @app.get("/xiaozhi/ota/")
    def xiaozhi_ota_health(request: Request) -> dict[str, Any]:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host")
        return {
            "ok": True,
            "service": "dsh-xiaozhi-ota",
            "websocket_url": xiaozhi_hub.resolve_ws_url(host, scheme),
            "pairing_mode": xiaozhi_hub.pairing_mode,
            "opus_available": opus_available(),
        }

    @app.post("/xiaozhi/ota")
    @app.post("/xiaozhi/ota/")
    async def xiaozhi_ota_query(
        request: Request,
        device_id: str | None = Header(default=None, alias="Device-Id"),
        client_id: str | None = Header(default=None, alias="Client-Id"),
        user_agent: str | None = Header(default=None, alias="User-Agent"),
    ) -> JSONResponse:
        raw_body = await request.body()
        payload: dict[str, Any] = {}
        if raw_body:
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
                if isinstance(parsed, dict):
                    payload = parsed
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid OTA JSON body") from exc
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host")
        remote_ip = request.client.host if request.client else None
        result = await run_in_threadpool(
            xiaozhi_hub.handle_ota,
            device_id=device_id or payload.get("mac_address"),
            client_id=client_id or payload.get("uuid"),
            user_agent=user_agent,
            payload=payload,
            host_header=host,
            scheme=scheme,
            remote_ip=remote_ip,
        )
        return JSONResponse(result)

    @app.post("/xiaozhi/ota/activate")
    @app.post("/xiaozhi/ota/activate/")
    async def xiaozhi_ota_activate(
        device_id: str | None = Header(default=None, alias="Device-Id"),
        client_id: str | None = Header(default=None, alias="Client-Id"),
    ) -> JSONResponse:
        status_code, body = await run_in_threadpool(
            xiaozhi_hub.check_activation,
            device_id=device_id,
            client_id=client_id,
        )
        return JSONResponse(body, status_code=status_code)

    # ------------------------------------------------------------------
    # Camera Multipart Vision Explain Endpoint (`self.camera.take_photo`)
    # ------------------------------------------------------------------

    @app.post("/xiaozhi/vision/explain")
    @app.post("/xiaozhi/vision/explain/")
    async def xiaozhi_vision_explain(
        request: Request,
        authorization: str | None = Header(default=None),
        device_id: str | None = Header(default=None, alias="Device-Id"),
        client_id: str | None = Header(default=None, alias="Client-Id"),
    ) -> JSONResponse:
        if gateway_settings.token and _extract_bearer(authorization) != gateway_settings.token:
            raise HTTPException(status_code=401, detail="invalid vision token")
        body = await request.body()
        if len(body) > gateway_settings.max_wav_bytes:
            raise HTTPException(status_code=413, detail="Image upload is too large")
        content_type = request.headers.get("content-type", "")
        try:
            upload = parse_multipart_vision(content_type, body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        norm_id = normalize_device_id(device_id, fallback_client_id=client_id)
        try:
            result = await run_in_threadpool(
                xiaozhi_hub.vision.explain,
                upload,
                device_id=norm_id,
            )
        except Exception as exc:
            logger.exception("Vision explain failed for %s", norm_id)
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return JSONResponse(result)

    # ------------------------------------------------------------------
    # Zero-Hardware Browser Virtual Xiaozhi S3-BOX Simulator
    # ------------------------------------------------------------------

    @app.get("/xiaozhi/simulator", response_class=HTMLResponse)
    @app.get("/xiaozhi/simulator/", response_class=HTMLResponse)
    def xiaozhi_simulator_page() -> HTMLResponse:
        return HTMLResponse(
            render_xiaozhi_simulator_html(token_required=bool(gateway_settings.token))
        )

    @app.get("/xiaozhi/companion", response_class=HTMLResponse)
    @app.get("/xiaozhi/companion/", response_class=HTMLResponse)
    def xiaozhi_companion_page() -> HTMLResponse:
        return HTMLResponse(render_companion_html())

    # ------------------------------------------------------------------
    # REST Control & Bridge Plane for DSH Plugin (`dsh-xiaozhi`) & Console
    # ------------------------------------------------------------------

    @app.get("/v1/xiaozhi/status")
    def xiaozhi_status(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize_control(request, authorization, readonly=True)
        fleet = xiaozhi_hub.list_devices_view()
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host")
        return {
            "ok": True,
            "opus_available": opus_available(),
            "opus_version": opus_version(),
            "vision_vlm_configured": xiaozhi_hub.vision.configured,
            "pairing_mode": xiaozhi_hub.pairing_mode,
            "ota_url": f"{scheme}://{host or '127.0.0.1:8780'}/xiaozhi/ota/",
            "websocket_url": xiaozhi_hub.resolve_ws_url(host, scheme),
            "simulator_url": f"{scheme}://{host or '127.0.0.1:8780'}/xiaozhi/simulator",
            "online_count": fleet["online_count"],
            "total_count": fleet["total_count"],
            "pending_activations": fleet["pending_activations"],
        }

    @app.get("/v1/xiaozhi/devices")
    def xiaozhi_devices(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize_control(request, authorization, readonly=True)
        return xiaozhi_hub.list_devices_view()

    @app.post("/v1/xiaozhi/approve")
    async def xiaozhi_approve(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> JSONResponse:
        authorize_control(request, authorization, readonly=False)
        body = await request.json()
        identifier = str(body.get("identifier") or body.get("code") or body.get("device_id") or "").strip()
        if not identifier:
            raise HTTPException(status_code=400, detail="identifier or 6-digit code is required")
        approved = await run_in_threadpool(
            xiaozhi_hub.store.approve,
            identifier,
            label=body.get("label"),
            room=body.get("room"),
        )
        if approved is None:
            raise HTTPException(status_code=404, detail=f"No Xiaozhi device matched '{identifier}'")
        return JSONResponse({"ok": True, "device": approved})

    @app.post("/v1/xiaozhi/devices/{device_id}/mcp/call")
    async def xiaozhi_mcp_call(
        device_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> JSONResponse:
        authorize_control(request, authorization, readonly=False)
        body = await request.json()
        tool_name = str(body.get("name") or body.get("tool") or "").strip()
        if not tool_name:
            raise HTTPException(status_code=400, detail="MCP tool name is required")
        arguments = body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
        timeout = float(body.get("timeout_seconds") or 20.0)
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host")
        vision_url = xiaozhi_hub.resolve_vision_url(host, scheme)
        try:
            result = await xiaozhi_hub.call_device_tool(
                device_id,
                tool_name=tool_name,
                arguments=arguments,
                vision_url=vision_url,
                timeout=timeout,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail=f"Device MCP call '{tool_name}' timed out") from exc
        return JSONResponse(result)

    @app.post("/v1/xiaozhi/devices/{device_id}/notify")
    async def xiaozhi_notify(
        device_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> JSONResponse:
        authorize_control(request, authorization, readonly=False)
        body = await request.json()
        message = str(body.get("message") or "").strip()
        emotion = body.get("emotion")
        alert_status = body.get("status") or body.get("title")
        speak = bool(body.get("speak", bool(message)))
        pcm_24k: bytes | None = None
        if speak and message and hasattr(assistant, "synthesize_pcm"):
            pcm_24k = await run_in_threadpool(assistant.synthesize_pcm, message)
        try:
            result = await xiaozhi_hub.push_notification(
                device_id,
                message=message,
                emotion=emotion,
                alert_status=str(alert_status) if alert_status else None,
                pcm_24k=pcm_24k,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return JSONResponse(result)

    # ------------------------------------------------------------------
    # Official Full-Duplex Xiaozhi WebSocket Channel (`/xiaozhi/v1/`)
    # ------------------------------------------------------------------

    @app.websocket("/xiaozhi/v1")
    @app.websocket("/xiaozhi/v1/")
    async def xiaozhi_websocket(websocket: WebSocket) -> None:
        if not validate_ws_token(websocket):
            await websocket.close(code=4401, reason="Invalid device token")
            return
        await websocket.accept()

        raw_dev_id = (
            websocket.headers.get("device-id")
            or websocket.query_params.get("device-id")
            or websocket.headers.get("x-device-id")
        )
        client_id = websocket.headers.get("client-id") or websocket.query_params.get("client-id")
        header_proto = websocket.headers.get("protocol-version") or websocket.query_params.get(
            "protocol-version"
        )
        proto_version = int(header_proto) if (header_proto and header_proto.isdigit()) else 1
        device_id = normalize_device_id(raw_dev_id, fallback_client_id=client_id)
        session_id = f"xz-{uuid.uuid4().hex[:12]}"
        remote_ip = websocket.client.host if websocket.client else None
        host_header = websocket.headers.get("x-forwarded-host") or websocket.headers.get("host")
        scheme = websocket.headers.get("x-forwarded-proto") or "http"
        vision_url = xiaozhi_hub.resolve_vision_url(host_header, scheme)

        codec: XiaozhiAudioStreamCodec | None = None
        endpoint_buf = XiaozhiAutoEndpointBuffer(
            sample_rate=16_000,
            vad_threshold=config.audio.vad_threshold,
            min_speech_ms=config.audio.min_speech_ms,
            silence_ms=config.audio.silence_ms,
            pre_roll_ms=config.audio.pre_roll_ms,
            max_utterance_seconds=config.audio.max_utterance_seconds,
            turn_detector=getattr(assistant, "turn_detector", None),
        )
        ws_send_lock = asyncio.Lock()
        active_turn_task: asyncio.Task[None] | None = None
        current_cancel_event = threading.Event()
        warmup_task: asyncio.Task[Any] | None = None
        live_session: XiaozhiLiveSession | None = None
        listening_active = False
        listen_mode = "auto"

        async def send_json_raw(payload: dict[str, Any]) -> None:
            async with ws_send_lock:
                await websocket.send_text(json.dumps(payload, ensure_ascii=False))

        async def send_binary_raw(frame: bytes) -> None:
            async with ws_send_lock:
                await websocket.send_bytes(frame)

        async def stream_pcm_to_device(
            pcm_bytes: bytes,
            source_rate: int = 24_000,
            subtitle: str | None = None,
            cancel_event: threading.Event | None = None,
        ) -> None:
            if codec is None or not pcm_bytes:
                return
            codec.reset_downlink()
            await send_json_raw({"session_id": session_id, "type": "tts", "state": "start"})
            if subtitle:
                await send_json_raw(
                    {
                        "session_id": session_id,
                        "type": "tts",
                        "state": "sentence_start",
                        "text": subtitle,
                    }
                )
            ts_ms = 0
            try:
                for encoded in codec.push_downlink_pcm(
                    pcm_bytes, source_rate=source_rate, flush=True
                ):
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    wire = pack_binary_frame(
                        encoded,
                        version=proto_version,
                        payload_type="audio",
                        timestamp_ms=ts_ms,
                    )
                    await send_binary_raw(wire)
                    ts_ms += codec.frame_duration_ms
                    if gateway_settings.frame_pacing_ms > 0:
                        await asyncio.sleep(gateway_settings.frame_pacing_ms / 1000.0)
            finally:
                await send_json_raw({"session_id": session_id, "type": "tts", "state": "stop"})

        def cancel_active_turn(_reason: str = "aborted") -> None:
            nonlocal current_cancel_event
            current_cancel_event.set()
            if active_turn_task is not None and not active_turn_task.done():
                active_turn_task.cancel()

        async def execute_turn_from_recording(recording: Recording) -> None:
            nonlocal current_cancel_event
            cancel_ev = threading.Event()
            current_cancel_event = cancel_ev
            if live_session is not None:
                live_session.state = "thinking"
            loop = asyncio.get_running_loop()

            await send_json_raw(emotion_packet("thinking").to_message(session_id))
            record_info = xiaozhi_hub.store.get(device_id) or {}
            device_label = record_info.get("room") or record_info.get("label")

            if hasattr(assistant, "prepare_streaming_turn"):
                stt_sent = False

                def on_stt(transcript: str, _obs: SpeechObservation) -> None:
                    nonlocal stt_sent
                    stt_sent = True
                    asyncio.run_coroutine_threadsafe(
                        send_json_raw(
                            {"session_id": session_id, "type": "stt", "text": transcript}
                        ),
                        loop,
                    )

                try:
                    plan: StreamingTurnPlan = await run_in_threadpool(
                        assistant.prepare_streaming_turn,
                        recording,
                        device_id=device_id,
                        device_label=device_label,
                        on_stt=on_stt,
                    )
                except NoTranscriptError:
                    if live_session is not None:
                        live_session.state = "listening" if listening_active else "idle"
                    await send_json_raw(emotion_packet("neutral").to_message(session_id))
                    return
                if cancel_ev.is_set():
                    return
                if not stt_sent:
                    await send_json_raw(
                        {"session_id": session_id, "type": "stt", "text": plan.transcript}
                    )
                await _stream_plan_to_device(plan, cancel_ev)
            else:
                # Legacy/FakeAssistant fallback used in lightweight unit tests.
                result = await run_in_threadpool(
                    assistant.process,
                    recording.as_wav(16_000),
                    device_id=device_id,
                )
                if cancel_ev.is_set():
                    return
                transcript = str(result.get("transcript") or "")
                response_text = str(result.get("response") or "")
                if transcript:
                    await send_json_raw(
                        {"session_id": session_id, "type": "stt", "text": transcript}
                    )
                emo = infer_xiaozhi_emotion(response_text)
                await send_json_raw(emo.to_message(session_id))
                xiaozhi_hub.store.update_turn_context(
                    device_id,
                    emotion=emo.emotion,
                    speaker_id=result.get("speaker_id"),
                )
                pcm_b64 = result.get("audio_pcm_b64") or ""
                pcm_raw = base64.b64decode(pcm_b64) if pcm_b64 else b""
                if live_session is not None:
                    live_session.state = "speaking"
                await send_json_raw({"session_id": session_id, "type": "tts", "state": "start"})
                if response_text:
                    await send_json_raw(
                        {
                            "session_id": session_id,
                            "type": "tts",
                            "state": "sentence_start",
                            "text": response_text,
                        }
                    )
                if pcm_raw and codec is not None:
                    codec.reset_downlink()
                    for encoded in codec.push_downlink_pcm(
                        pcm_raw,
                        source_rate=int(result.get("audio_sample_rate") or 24_000),
                        flush=True,
                    ):
                        if cancel_ev.is_set():
                            break
                        await send_binary_raw(
                            pack_binary_frame(encoded, version=proto_version, payload_type="audio")
                        )
                await send_json_raw({"session_id": session_id, "type": "tts", "state": "stop"})
                if live_session is not None:
                    live_session.state = "listening" if listening_active else "idle"

        async def execute_turn_from_text(prompt_text: str) -> None:
            nonlocal current_cancel_event
            cancel_ev = threading.Event()
            current_cancel_event = cancel_ev
            if live_session is not None:
                live_session.state = "thinking"
            await send_json_raw({"session_id": session_id, "type": "stt", "text": prompt_text})
            await send_json_raw(emotion_packet("thinking").to_message(session_id))
            record_info = xiaozhi_hub.store.get(device_id) or {}
            device_label = record_info.get("room") or record_info.get("label")
            if hasattr(assistant, "prepare_text_turn"):
                plan = await run_in_threadpool(
                    assistant.prepare_text_turn,
                    prompt_text,
                    device_id=device_id,
                    device_label=device_label,
                )
                if not cancel_ev.is_set():
                    await _stream_plan_to_device(plan, cancel_ev)

        async def _stream_plan_to_device(
            plan: StreamingTurnPlan,
            cancel_ev: threading.Event,
        ) -> None:
            if codec is None:
                return
            await send_json_raw(plan.emotion.to_message(session_id))
            xiaozhi_hub.store.update_turn_context(
                device_id,
                emotion=plan.emotion.emotion,
                speaker_id=plan.speaker_id,
            )
            if live_session is not None:
                live_session.state = "speaking"
            codec.reset_downlink()
            await send_json_raw({"session_id": session_id, "type": "tts", "state": "start"})
            ts_ms = 0
            try:
                while not cancel_ev.is_set():
                    next_seg = await run_in_threadpool(next, plan.tts_segments, None)
                    if next_seg is None or cancel_ev.is_set():
                        break
                    segment_text, chunks_iter = next_seg
                    await send_json_raw(
                        {
                            "session_id": session_id,
                            "type": "tts",
                            "state": "sentence_start",
                            "text": segment_text,
                        }
                    )
                    chunk_it = iter(chunks_iter)
                    while not cancel_ev.is_set():
                        pcm_chunk = await run_in_threadpool(next, chunk_it, None)
                        if pcm_chunk is None or cancel_ev.is_set():
                            break
                        for encoded in codec.push_downlink_pcm(
                            bytes(pcm_chunk), source_rate=24_000, flush=False
                        ):
                            if cancel_ev.is_set():
                                break
                            await send_binary_raw(
                                pack_binary_frame(
                                    encoded,
                                    version=proto_version,
                                    payload_type="audio",
                                    timestamp_ms=ts_ms,
                                )
                            )
                            ts_ms += codec.frame_duration_ms
                            if gateway_settings.frame_pacing_ms > 0:
                                await asyncio.sleep(gateway_settings.frame_pacing_ms / 1000.0)
                if not cancel_ev.is_set():
                    for tail in codec.push_downlink_pcm(b"", source_rate=24_000, flush=True):
                        await send_binary_raw(
                            pack_binary_frame(
                                tail,
                                version=proto_version,
                                payload_type="audio",
                                timestamp_ms=ts_ms,
                            )
                        )
                        ts_ms += codec.frame_duration_ms
            finally:
                await send_json_raw({"session_id": session_id, "type": "tts", "state": "stop"})
                if live_session is not None:
                    live_session.state = "listening" if listening_active else "idle"

        def launch_turn(coro: Any) -> None:
            nonlocal active_turn_task
            cancel_active_turn("superseded")
            active_turn_task = asyncio.create_task(coro)

        async def handle_json_message(msg: dict[str, Any]) -> bool:
            """Process one Xiaozhi JSON control message; return False if connection must close."""

            nonlocal codec, proto_version, live_session, warmup_task, listening_active, listen_mode
            msg_type = str(msg.get("type") or "").strip().lower()

            if msg_type == "hello":
                if isinstance(msg.get("version"), int) and msg["version"] in {1, 2, 3}:
                    proto_version = int(msg["version"])
                audio_params = (
                    msg.get("audio_params") if isinstance(msg.get("audio_params"), dict) else {}
                )
                req_fmt = str(audio_params.get("format") or "opus").strip().lower()
                uplink_fmt = "pcm" if req_fmt == "pcm" else "opus"
                downlink_fmt = uplink_fmt
                uplink_rate = int(audio_params.get("sample_rate") or 16_000)
                channels = int(audio_params.get("channels") or 1)
                frame_ms = int(audio_params.get("frame_duration") or 60)
                downlink_rate = 24_000
                try:
                    if codec is not None:
                        codec.close()
                    codec = XiaozhiAudioStreamCodec(
                        uplink_format=uplink_fmt,  # type: ignore[arg-type]
                        downlink_format=downlink_fmt,  # type: ignore[arg-type]
                        uplink_sample_rate=uplink_rate,
                        downlink_sample_rate=downlink_rate,
                        channels=channels,
                        frame_duration_ms=frame_ms,
                    )
                except OpusCodecError as exc:
                    await send_json_raw(
                        {
                            "session_id": session_id,
                            "type": "alert",
                            "status": "Codec Error",
                            "message": str(exc),
                            "emotion": "sad",
                        }
                    )
                    return False

                features = msg.get("features") if isinstance(msg.get("features"), dict) else {}
                live_session = XiaozhiLiveSession(
                    device_id=device_id,
                    session_id=session_id,
                    client_id=client_id,
                    protocol_version=proto_version,
                    send_json=send_json_raw,
                    send_audio_pcm=stream_pcm_to_device,
                    abort_current_speech=cancel_active_turn,
                    remote_ip=remote_ip,
                    audio_format=uplink_fmt,
                    uplink_sample_rate=uplink_rate,
                    downlink_sample_rate=downlink_rate,
                    frame_duration_ms=codec.frame_duration_ms,
                    features=features,
                )
                record = await run_in_threadpool(xiaozhi_hub.register_live_session, live_session)
                if not record.get("approved"):
                    code = record.get("activation_code") or "------"
                    await send_json_raw(
                        {
                            "session_id": session_id,
                            "type": "alert",
                            "status": "需要配对批准",
                            "message": f"配对码 {code}，请在 DSH Voice 批准绑定",
                            "emotion": "winking",
                        }
                    )
                    return False

                await send_json_raw(
                    {
                        "type": "hello",
                        "version": proto_version,
                        "transport": "websocket",
                        "session_id": session_id,
                        "audio_params": {
                            "format": downlink_fmt,
                            "sample_rate": downlink_rate,
                            "channels": 1,
                            "frame_duration": codec.frame_duration_ms,
                        },
                    }
                )
                if warmup_task is None or warmup_task.done():
                    warmup_task = asyncio.create_task(
                        xiaozhi_hub.warmup_mcp(live_session, vision_url=vision_url)
                    )
                return True

            if msg_type == "mcp":
                payload = msg.get("payload")
                if live_session is not None and isinstance(payload, dict):
                    live_session.resolve_mcp_message(payload)
                return True

            if msg_type == "abort":
                cancel_active_turn(str(msg.get("reason") or "device_abort"))
                endpoint_buf.reset()
                if live_session is not None:
                    live_session.state = "idle"
                return True

            if msg_type == "listen":
                state = str(msg.get("state") or "").strip().lower()
                if msg.get("mode"):
                    listen_mode = str(msg["mode"]).strip().lower()
                    if live_session is not None:
                        live_session.listen_mode = listen_mode

                if state == "detect":
                    cancel_active_turn("wake_word_detected")
                    if bool(msg.get("direct_prompt")) and isinstance(msg.get("text"), str):
                        launch_turn(execute_turn_from_text(msg["text"]))
                    else:
                        await send_json_raw(emotion_packet("happy").to_message(session_id))
                    return True

                if state == "start":
                    cancel_active_turn("listen_start")
                    endpoint_buf.reset()
                    listening_active = True
                    if live_session is not None:
                        live_session.state = "listening"
                    return True

                if state == "stop":
                    listening_active = False
                    recording = endpoint_buf.flush()
                    if recording is not None:
                        launch_turn(execute_turn_from_recording(recording))
                    elif live_session is not None:
                        live_session.state = "idle"
                    return True

            return True

        try:
            while True:
                ws_event = await websocket.receive()
                if ws_event.get("type") == "websocket.disconnect":
                    break
                text_data = ws_event.get("text")
                bytes_data = ws_event.get("bytes")

                if text_data is not None:
                    try:
                        parsed_json = json.loads(text_data)
                    except ValueError:
                        logger.warning("Ignoring malformed JSON from Xiaozhi device %s", device_id)
                        continue
                    if isinstance(parsed_json, dict):
                        keep_open = await handle_json_message(parsed_json)
                        if not keep_open:
                            await websocket.close(code=4403, reason="Device not ready or unapproved")
                            break
                elif bytes_data is not None and codec is not None:
                    try:
                        unpacked = unpack_binary_frame(bytes_data, version=proto_version)
                    except ValueError as exc:
                        logger.warning("Bad binary frame from %s: %s", device_id, exc)
                        continue
                    if unpacked.payload_type == "json":
                        try:
                            embedded = json.loads(unpacked.payload.decode("utf-8"))
                            if isinstance(embedded, dict):
                                keep_open = await handle_json_message(embedded)
                                if not keep_open:
                                    await websocket.close(code=4403)
                                    break
                        except ValueError:
                            continue
                        continue

                    if not listening_active:
                        continue
                    try:
                        samples = codec.decode_uplink(unpacked.payload)
                    except OpusCodecError as exc:
                        logger.warning("Opus decode error on %s: %s", device_id, exc)
                        continue
                    if samples.size == 0:
                        continue

                    if listen_mode == "manual":
                        # Manual press-to-talk buffers until explicit listen:stop.
                        endpoint_buf._captured.append(samples)
                        endpoint_buf._captured_samples += samples.size
                        if (
                            endpoint_buf._captured_samples / endpoint_buf.sample_rate
                            >= endpoint_buf.max_utterance_seconds
                        ):
                            listening_active = False
                            rec = endpoint_buf.flush()
                            if rec is not None:
                                launch_turn(execute_turn_from_recording(rec))
                    else:
                        # Auto / Realtime mode: server-side VAD + Pipecat Smart Turn v3.2!
                        rec = endpoint_buf.push_samples(samples)
                        if rec is not None:
                            if listen_mode != "realtime":
                                listening_active = False
                            launch_turn(execute_turn_from_recording(rec))
        except WebSocketDisconnect:
            pass
        finally:
            cancel_active_turn("websocket_closed")
            if warmup_task is not None and not warmup_task.done():
                warmup_task.cancel()
            if active_turn_task is not None and not active_turn_task.done():
                active_turn_task.cancel()
            if live_session is not None:
                await run_in_threadpool(xiaozhi_hub.unregister_live_session, live_session)
            if codec is not None:
                codec.close()

    return app


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--max-wav-bytes", type=int, default=None)
    parser.add_argument("--pairing-mode", choices=["auto", "code"], default=None)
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
    if args.pairing_mode is not None:
        settings.pairing_mode = args.pairing_mode
    app = create_app(
        config_path=args.config,
        settings=settings,
    )
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
