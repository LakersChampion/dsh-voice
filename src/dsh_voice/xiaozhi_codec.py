"""Opus/PCM audio codec, BinaryProtocol v1/v2/v3 framing, and streaming VAD for Xiaozhi ESP32."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import struct
from collections import deque
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from .audio import Recording

OPUS_OK = 0
OPUS_APPLICATION_VOIP = 2048
OPUS_APPLICATION_AUDIO = 2049
VALID_OPUS_RATES = {8_000, 12_000, 16_000, 24_000, 48_000}
VALID_FRAME_DURATIONS_MS = {10, 20, 40, 60}

BINARY_TYPE_AUDIO = 0
BINARY_TYPE_JSON = 1

_PROTO_V2 = struct.Struct("!HHIII")
_PROTO_V3 = struct.Struct("!BBH")

_OPUS_HANDLE: ctypes.CDLL | None = None
_OPUS_PROBED = False


class OpusCodecError(RuntimeError):
    """Raised when libopus is unavailable or returns an encode/decode error."""


@dataclass(frozen=True)
class BinaryFrame:
    """Decoded Xiaozhi WebSocket binary frame across protocol versions 1, 2, and 3."""

    version: int
    payload_type: Literal["audio", "json"]
    payload: bytes
    timestamp_ms: int = 0


def _candidate_opus_paths() -> list[str]:
    candidates: list[str] = []
    explicit = os.environ.get("DSH_OPUS_LIB", "").strip()
    if explicit:
        candidates.append(explicit)
    found = ctypes.util.find_library("opus")
    if found:
        candidates.append(found)
    project_root = Path(__file__).resolve().parents[2]
    for rel in (
        ".tools/opus/opus.dll",
        ".tools/opus/libopus-0.dll",
        ".tools/opus/libopus.so.0",
    ):
        local = project_root / rel
        if local.is_file():
            candidates.append(str(local))
    candidates.extend(
        [
            "libopus.so.0",
            "libopus.so",
            "/usr/lib/x86_64-linux-gnu/libopus.so.0",
            "/usr/lib/aarch64-linux-gnu/libopus.so.0",
            "opus.dll",
            "libopus-0.dll",
            "libopus.0.dylib",
            "libopus.dylib",
        ]
    )
    seen: set[str] = set()
    unique: list[str] = []
    for item in candidates:
        if item and item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def load_libopus() -> ctypes.CDLL | None:
    """Locate and bind libopus once per process, returning None if unavailable."""

    global _OPUS_HANDLE, _OPUS_PROBED
    if _OPUS_PROBED:
        return _OPUS_HANDLE
    _OPUS_PROBED = True
    for candidate in _candidate_opus_paths():
        try:
            lib = ctypes.CDLL(candidate)
            lib.opus_get_version_string.argtypes = []
            lib.opus_get_version_string.restype = ctypes.c_char_p
            lib.opus_strerror.argtypes = [ctypes.c_int]
            lib.opus_strerror.restype = ctypes.c_char_p
            lib.opus_encoder_create.argtypes = [
                ctypes.c_int32,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_int),
            ]
            lib.opus_encoder_create.restype = ctypes.c_void_p
            lib.opus_encode.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_int16),
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_int32,
            ]
            lib.opus_encode.restype = ctypes.c_int32
            lib.opus_encoder_destroy.argtypes = [ctypes.c_void_p]
            lib.opus_encoder_destroy.restype = None

            lib.opus_decoder_create.argtypes = [
                ctypes.c_int32,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_int),
            ]
            lib.opus_decoder_create.restype = ctypes.c_void_p
            lib.opus_decode.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_int32,
                ctypes.POINTER(ctypes.c_int16),
                ctypes.c_int,
                ctypes.c_int,
            ]
            lib.opus_decode.restype = ctypes.c_int
            lib.opus_decoder_destroy.argtypes = [ctypes.c_void_p]
            lib.opus_decoder_destroy.restype = None
            _OPUS_HANDLE = lib
            return lib
        except OSError:
            continue
    return None


def opus_available() -> bool:
    return load_libopus() is not None


def opus_version() -> str | None:
    lib = load_libopus()
    if lib is None:
        return None
    raw = lib.opus_get_version_string()
    return raw.decode("utf-8", errors="replace") if raw else "libopus"


def _opus_error_text(lib: ctypes.CDLL, code: int) -> str:
    raw = lib.opus_strerror(code)
    detail = raw.decode("utf-8", errors="replace") if raw else f"code {code}"
    return f"libopus error ({code}): {detail}"


class OpusFrameEncoder:
    """Stateful libopus mono/stereo PCM16 -> Opus frame encoder."""

    def __init__(
        self,
        sample_rate: int = 24_000,
        channels: int = 1,
        frame_duration_ms: int = 60,
        application: int = OPUS_APPLICATION_AUDIO,
    ) -> None:
        if sample_rate not in VALID_OPUS_RATES:
            raise ValueError(f"Unsupported Opus sample_rate: {sample_rate}")
        if channels not in {1, 2}:
            raise ValueError(f"Unsupported Opus channels: {channels}")
        if frame_duration_ms not in VALID_FRAME_DURATIONS_MS:
            raise ValueError(f"Unsupported Opus frame_duration_ms: {frame_duration_ms}")
        lib = load_libopus()
        if lib is None:
            raise OpusCodecError(
                "libopus runtime library not found (install libopus0 on Linux or set DSH_OPUS_LIB)"
            )
        self._lib = lib
        self.sample_rate = sample_rate
        self.channels = channels
        self.frame_duration_ms = frame_duration_ms
        self.frame_samples = (sample_rate * frame_duration_ms) // 1000
        self.frame_bytes = self.frame_samples * channels * 2
        err = ctypes.c_int(0)
        handle = lib.opus_encoder_create(sample_rate, channels, application, ctypes.byref(err))
        if not handle or err.value != OPUS_OK:
            raise OpusCodecError(_opus_error_text(lib, err.value))
        self._handle: int | None = handle
        self._out_buf = (ctypes.c_ubyte * 4000)()

    def encode_frame(self, pcm_bytes: bytes) -> bytes:
        if self._handle is None:
            raise OpusCodecError("Opus encoder is closed")
        if len(pcm_bytes) < self.frame_bytes:
            pcm_bytes = pcm_bytes + b"\x00" * (self.frame_bytes - len(pcm_bytes))
        elif len(pcm_bytes) > self.frame_bytes:
            pcm_bytes = pcm_bytes[: self.frame_bytes]
        pcm_array = (ctypes.c_int16 * (self.frame_samples * self.channels)).from_buffer_copy(
            pcm_bytes
        )
        encoded_len = self._lib.opus_encode(
            self._handle,
            pcm_array,
            self.frame_samples,
            self._out_buf,
            len(self._out_buf),
        )
        if encoded_len < 0:
            raise OpusCodecError(_opus_error_text(self._lib, int(encoded_len)))
        return bytes(self._out_buf[:encoded_len])

    def close(self) -> None:
        if self._handle is not None:
            self._lib.opus_encoder_destroy(self._handle)
            self._handle = None

    def __del__(self) -> None:
        with suppress(Exception):
            self.close()


class OpusFrameDecoder:
    """Stateful libopus Opus frame -> PCM16 numpy sample decoder."""

    def __init__(
        self,
        sample_rate: int = 16_000,
        channels: int = 1,
        max_frame_duration_ms: int = 60,
    ) -> None:
        if sample_rate not in VALID_OPUS_RATES:
            raise ValueError(f"Unsupported Opus sample_rate: {sample_rate}")
        if channels not in {1, 2}:
            raise ValueError(f"Unsupported Opus channels: {channels}")
        lib = load_libopus()
        if lib is None:
            raise OpusCodecError(
                "libopus runtime library not found (install libopus0 on Linux or set DSH_OPUS_LIB)"
            )
        self._lib = lib
        self.sample_rate = sample_rate
        self.channels = channels
        self.max_frame_samples = (sample_rate * max(max_frame_duration_ms, 120)) // 1000
        err = ctypes.c_int(0)
        handle = lib.opus_decoder_create(sample_rate, channels, ctypes.byref(err))
        if not handle or err.value != OPUS_OK:
            raise OpusCodecError(_opus_error_text(lib, err.value))
        self._handle: int | None = handle
        self._pcm_buf = (ctypes.c_int16 * (self.max_frame_samples * channels))()

    def decode_frame(self, opus_packet: bytes) -> np.ndarray:
        if self._handle is None:
            raise OpusCodecError("Opus decoder is closed")
        if not opus_packet:
            return np.zeros(0, dtype="<i2")
        in_buf = (ctypes.c_ubyte * len(opus_packet)).from_buffer_copy(opus_packet)
        decoded_samples = self._lib.opus_decode(
            self._handle,
            in_buf,
            len(opus_packet),
            self._pcm_buf,
            self.max_frame_samples,
            0,
        )
        if decoded_samples < 0:
            raise OpusCodecError(_opus_error_text(self._lib, int(decoded_samples)))
        total = decoded_samples * self.channels
        raw = ctypes.string_at(ctypes.addressof(self._pcm_buf), total * 2)
        samples = np.frombuffer(raw, dtype="<i2").copy()
        if self.channels == 2:
            samples = samples.reshape(-1, 2).mean(axis=1).astype("<i2")
        return samples

    def close(self) -> None:
        if self._handle is not None:
            self._lib.opus_decoder_destroy(self._handle)
            self._handle = None

    def __del__(self) -> None:
        with suppress(Exception):
            self.close()


def resample_pcm16(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Linear PCM16 mono resampler for matching TTS chunks to downlink rate."""

    if src_rate == dst_rate or samples.size == 0:
        return samples.astype("<i2", copy=False)
    dst_len = max(1, round(samples.size * dst_rate / src_rate))
    src_x = np.linspace(0.0, 1.0, num=samples.size, endpoint=False)
    dst_x = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
    interpolated = np.interp(dst_x, src_x, samples.astype(np.float32))
    return np.clip(np.round(interpolated), -32768, 32767).astype("<i2")


class XiaozhiAudioStreamCodec:
    """Per-connection audio codec supporting standard Xiaozhi Opus and Web Simulator PCM16."""

    def __init__(
        self,
        *,
        uplink_format: Literal["opus", "pcm"] = "opus",
        downlink_format: Literal["opus", "pcm"] = "opus",
        uplink_sample_rate: int = 16_000,
        downlink_sample_rate: int = 24_000,
        channels: int = 1,
        frame_duration_ms: int = 60,
    ) -> None:
        self.uplink_format = uplink_format
        self.downlink_format = downlink_format
        self.uplink_sample_rate = uplink_sample_rate
        self.downlink_sample_rate = downlink_sample_rate
        self.channels = channels
        self.frame_duration_ms = (
            frame_duration_ms if frame_duration_ms in VALID_FRAME_DURATIONS_MS else 60
        )
        self.downlink_frame_samples = (downlink_sample_rate * self.frame_duration_ms) // 1000
        self.downlink_frame_bytes = self.downlink_frame_samples * 2
        self._decoder: OpusFrameDecoder | None = None
        self._encoder: OpusFrameEncoder | None = None
        self._downlink_remainder = bytearray()

        if uplink_format == "opus":
            self._decoder = OpusFrameDecoder(
                sample_rate=uplink_sample_rate,
                channels=channels,
                max_frame_duration_ms=self.frame_duration_ms,
            )
        if downlink_format == "opus":
            self._encoder = OpusFrameEncoder(
                sample_rate=downlink_sample_rate,
                channels=1,
                frame_duration_ms=self.frame_duration_ms,
            )

    def decode_uplink(self, packet: bytes) -> np.ndarray:
        if not packet:
            return np.zeros(0, dtype="<i2")
        if self.uplink_format == "pcm":
            usable = len(packet) - (len(packet) % 2)
            if usable <= 0:
                return np.zeros(0, dtype="<i2")
            samples = np.frombuffer(packet[:usable], dtype="<i2").copy()
            if self.channels == 2 and samples.size >= 2:
                samples = samples.reshape(-1, 2).mean(axis=1).astype("<i2")
            return samples
        assert self._decoder is not None
        return self._decoder.decode_frame(packet)

    def push_downlink_pcm(
        self,
        pcm_bytes: bytes,
        *,
        source_rate: int = 24_000,
        flush: bool = False,
    ) -> Iterator[bytes]:
        if pcm_bytes:
            usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
            if usable > 0:
                samples = np.frombuffer(pcm_bytes[:usable], dtype="<i2")
                if source_rate != self.downlink_sample_rate:
                    samples = resample_pcm16(samples, source_rate, self.downlink_sample_rate)
                self._downlink_remainder.extend(samples.tobytes())

        frame_bytes = self.downlink_frame_bytes
        while len(self._downlink_remainder) >= frame_bytes:
            chunk = bytes(self._downlink_remainder[:frame_bytes])
            del self._downlink_remainder[:frame_bytes]
            yield self._encode_downlink_frame(chunk)

        if flush and self._downlink_remainder:
            padded = bytes(self._downlink_remainder) + b"\x00" * (
                frame_bytes - len(self._downlink_remainder)
            )
            self._downlink_remainder.clear()
            yield self._encode_downlink_frame(padded)

    def reset_downlink(self) -> None:
        self._downlink_remainder.clear()

    def _encode_downlink_frame(self, pcm_frame: bytes) -> bytes:
        if self.downlink_format == "pcm":
            return pcm_frame
        assert self._encoder is not None
        return self._encoder.encode_frame(pcm_frame)

    def close(self) -> None:
        if self._decoder is not None:
            self._decoder.close()
            self._decoder = None
        if self._encoder is not None:
            self._encoder.close()
            self._encoder = None


def pack_binary_frame(
    payload: bytes,
    *,
    version: int = 1,
    payload_type: Literal["audio", "json"] = "audio",
    timestamp_ms: int = 0,
) -> bytes:
    """Pack an audio or JSON payload into Xiaozhi WebSocket BinaryProtocol v1, v2, or v3."""

    raw_type = BINARY_TYPE_AUDIO if payload_type == "audio" else BINARY_TYPE_JSON
    if version <= 1:
        return payload
    if version == 2:
        return (
            _PROTO_V2.pack(
                2,
                raw_type,
                0,
                int(timestamp_ms) & 0xFFFFFFFF,
                len(payload),
            )
            + payload
        )
    if version == 3:
        if len(payload) > 0xFFFF:
            raise ValueError(f"BinaryProtocol3 payload exceeds 65535 bytes: {len(payload)}")
        return _PROTO_V3.pack(raw_type, 0, len(payload)) + payload
    raise ValueError(f"Unsupported Xiaozhi binary protocol version: {version}")


def unpack_binary_frame(raw: bytes, *, version: int = 1) -> BinaryFrame:
    """Unpack a Xiaozhi WebSocket binary frame according to negotiated protocol version."""

    if version <= 1:
        return BinaryFrame(version=1, payload_type="audio", payload=raw, timestamp_ms=0)
    if version == 2:
        if len(raw) < _PROTO_V2.size:
            raise ValueError(f"BinaryProtocol2 frame too short ({len(raw)} < 16)")
        ver, msg_type, _reserved, timestamp_ms, payload_size = _PROTO_V2.unpack_from(raw, 0)
        end = _PROTO_V2.size + payload_size
        if len(raw) < end:
            raise ValueError(
                f"BinaryProtocol2 truncated payload ({len(raw) - _PROTO_V2.size} < {payload_size})"
            )
        kind: Literal["audio", "json"] = "json" if msg_type == BINARY_TYPE_JSON else "audio"
        return BinaryFrame(
            version=ver or 2,
            payload_type=kind,
            payload=raw[_PROTO_V2.size : end],
            timestamp_ms=timestamp_ms,
        )
    if version == 3:
        if len(raw) < _PROTO_V3.size:
            raise ValueError(f"BinaryProtocol3 frame too short ({len(raw)} < 4)")
        msg_type, _reserved, payload_size = _PROTO_V3.unpack_from(raw, 0)
        end = _PROTO_V3.size + payload_size
        if len(raw) < end:
            raise ValueError(
                f"BinaryProtocol3 truncated payload ({len(raw) - _PROTO_V3.size} < {payload_size})"
            )
        kind = "json" if msg_type == BINARY_TYPE_JSON else "audio"
        return BinaryFrame(
            version=3,
            payload_type=kind,
            payload=raw[_PROTO_V3.size : end],
            timestamp_ms=0,
        )
    raise ValueError(f"Unsupported Xiaozhi binary protocol version: {version}")


class XiaozhiAutoEndpointBuffer:
    """Server-side VAD + Pipecat Smart Turn v3.2 endpointing for Xiaozhi auto/realtime modes."""

    def __init__(
        self,
        *,
        sample_rate: int = 16_000,
        vad_threshold: float = 0.015,
        min_speech_ms: int = 240,
        silence_ms: int = 850,
        pre_roll_ms: int = 300,
        max_utterance_seconds: float = 60.0,
        turn_detector: Any | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.vad_threshold = vad_threshold
        self.min_speech_ms = min_speech_ms
        self.silence_ms = silence_ms
        self.pre_roll_ms = pre_roll_ms
        self.max_utterance_seconds = max_utterance_seconds
        self.turn_detector = turn_detector
        self._pre_roll: deque[np.ndarray] = deque()
        self._pre_roll_samples = 0
        self._max_pre_roll_samples = int(sample_rate * (pre_roll_ms / 1000.0))
        self._captured: list[np.ndarray] = []
        self._captured_samples = 0
        self._speech_ms = 0.0
        self._trailing_silence_ms = 0.0
        self._last_probe_silence_ms = 0.0
        self._in_speech = False
        self._endpoint_probability: float | None = None
        self._endpoint_model: str | None = None

    def reset(self) -> None:
        self._pre_roll.clear()
        self._pre_roll_samples = 0
        self._captured.clear()
        self._captured_samples = 0
        self._speech_ms = 0.0
        self._trailing_silence_ms = 0.0
        self._last_probe_silence_ms = 0.0
        self._in_speech = False
        self._endpoint_probability = None
        self._endpoint_model = None

    @property
    def has_speech(self) -> bool:
        return self._in_speech and self._speech_ms >= self.min_speech_ms

    def push_samples(self, samples: np.ndarray) -> Recording | None:
        """Ingest decoded mono PCM16 samples; return a complete Recording once speech ends."""

        if samples.size == 0:
            return None
        frame_ms = (samples.size / self.sample_rate) * 1000.0
        rms = float(np.sqrt(np.mean((samples.astype(np.float32) / 32768.0) ** 2)))
        is_voiced = rms >= self.vad_threshold

        if not self._in_speech:
            if is_voiced:
                self._in_speech = True
                while self._pre_roll:
                    pre = self._pre_roll.popleft()
                    self._captured.append(pre)
                    self._captured_samples += pre.size
                self._pre_roll_samples = 0
                self._captured.append(samples)
                self._captured_samples += samples.size
                self._speech_ms = frame_ms
                self._trailing_silence_ms = 0.0
            else:
                self._pre_roll.append(samples)
                self._pre_roll_samples += samples.size
                while (
                    self._pre_roll
                    and self._pre_roll_samples - self._pre_roll[0].size
                    > self._max_pre_roll_samples
                ):
                    dropped = self._pre_roll.popleft()
                    self._pre_roll_samples -= dropped.size
            return None

        self._captured.append(samples)
        self._captured_samples += samples.size
        if is_voiced:
            self._speech_ms += frame_ms
            self._trailing_silence_ms = 0.0
            self._last_probe_silence_ms = 0.0
        else:
            self._trailing_silence_ms += frame_ms

        total_seconds = self._captured_samples / self.sample_rate
        if total_seconds >= self.max_utterance_seconds:
            return self.flush()

        if self._speech_ms < self.min_speech_ms:
            if self._trailing_silence_ms >= max(self.silence_ms, 900):
                self.reset()
            return None

        if self._should_complete():
            return self.flush()
        return None

    def _should_complete(self) -> bool:
        detector = self.turn_detector
        predict = getattr(detector, "predict", None) if detector is not None else None
        if callable(predict):
            cfg = getattr(detector, "config", None)
            probe_after = float(getattr(cfg, "probe_after_ms", 300))
            complete_after = float(getattr(cfg, "complete_after_silence_ms", 650))
            check_interval = float(getattr(cfg, "check_interval_ms", 250))
            max_wait_fn = getattr(detector, "max_wait_ms", None)
            max_wait = float(max_wait_fn()) if callable(max_wait_fn) else 3500.0
            threshold_fn = getattr(detector, "threshold", None)
            threshold = float(threshold_fn()) if callable(threshold_fn) else 0.55

            if self._trailing_silence_ms < probe_after:
                return False
            if self._trailing_silence_ms >= max_wait:
                return True
            if self._trailing_silence_ms - self._last_probe_silence_ms >= check_interval:
                self._last_probe_silence_ms = self._trailing_silence_ms
                joined = np.concatenate(self._captured).astype("<i2", copy=False)
                try:
                    prediction = predict(joined, self.sample_rate)
                except Exception:  # noqa: BLE001 - fall back to silence_ms
                    prediction = None
                if prediction is not None:
                    self._endpoint_probability = float(prediction.probability)
                    self._endpoint_model = str(prediction.model)
                    return bool(
                        self._trailing_silence_ms >= complete_after
                        and float(prediction.probability) >= threshold
                    )
        return self._trailing_silence_ms >= self.silence_ms

    def flush(self) -> Recording | None:
        """Force-complete any buffered utterance (used on manual listen:stop)."""

        if not self._captured:
            self.reset()
            return None
        joined = np.concatenate(self._captured).astype("<i2", copy=False)
        silence_ms = int(self._trailing_silence_ms) if self._trailing_silence_ms > 0 else None
        prob = self._endpoint_probability
        model = self._endpoint_model
        self.reset()
        if joined.size == 0:
            return None
        return Recording(
            samples=joined,
            sample_rate=self.sample_rate,
            duration_seconds=joined.size / self.sample_rate,
            endpoint_probability=prob,
            endpoint_silence_ms=silence_ms,
            endpoint_model=model,
        )
