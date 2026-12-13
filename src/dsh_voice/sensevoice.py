"""SenseVoice speech-input client and local service lifecycle."""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Protocol

import httpx

from .config import SpeechInputConfig
from .errors import SpeechInputError
from .speech_input import SpeechObservation

logger = logging.getLogger(__name__)


class FallbackRecognizer(Protocol):
    def transcribe(self, wav_bytes: bytes) -> str: ...


class SenseVoiceSpeechClient:
    """Call the local SenseVoice sidecar, with an optional DeepSeek fallback."""

    def __init__(
        self,
        config: SpeechInputConfig,
        *,
        fallback: FallbackRecognizer | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.config = config
        self.fallback = fallback
        self._client = httpx.Client(
            timeout=httpx.Timeout(config.request_timeout_seconds, connect=2.0),
            follow_redirects=False,
            transport=transport,
        )
        self._process: subprocess.Popen[bytes] | None = None
        self._log_handle: Any | None = None
        self._service_lock = threading.RLock()

    def transcribe(self, wav_bytes: bytes) -> SpeechObservation:
        if not wav_bytes:
            raise SpeechInputError("Cannot transcribe an empty recording.")

        if not self._ensure_service():
            return self._fallback_or_raise(
                wav_bytes,
                "SenseVoice service is unavailable.",
            )

        try:
            response = self._client.post(
                f"{self.config.service_url}/transcribe",
                content=wav_bytes,
                headers={
                    "content-type": "audio/wav",
                    "x-sensevoice-language": self.config.language,
                },
            )
            if response.status_code != 200:
                raise SpeechInputError(
                    f"SenseVoice returned HTTP {response.status_code}: "
                    f"{response.text[:300]}"
                )
            payload = response.json()
            text = payload.get("text")
            if not isinstance(text, str) or not text.strip():
                raise SpeechInputError("SenseVoice returned no transcript.")
            events = payload.get("events", [])
            if not isinstance(events, list):
                events = []
            return SpeechObservation(
                text=text.strip(),
                provider="sensevoice",
                language=_clean_metadata(payload.get("language")),
                emotion=_clean_metadata(payload.get("emotion")),
                events=tuple(
                    item.strip()
                    for item in events
                    if isinstance(item, str) and item.strip()
                ),
                speaker_id=_clean_metadata(payload.get("speaker_id")),
                speaker_similarity=_optional_float(
                    payload.get("speaker_similarity")
                ),
                speaker_is_new=_optional_bool(payload.get("speaker_is_new")),
                speaker_expires_at_ms=_optional_int(
                    payload.get("speaker_expires_at_ms")
                ),
                speaker_retention_days=_optional_int(
                    payload.get("speaker_retention_days")
                ),
                speaker_observations=_optional_int(
                    payload.get("speaker_observations")
                ),
                raw=payload,
            )
        except (httpx.HTTPError, ValueError, SpeechInputError) as exc:
            return self._fallback_or_raise(wav_bytes, str(exc))

    def ensure_service(self) -> bool:
        return self._ensure_service()

    def status(self) -> dict[str, Any]:
        healthy = self._is_healthy()
        return {
            "provider": "sensevoice",
            "service_url": self.config.service_url,
            "service_ready": healthy,
            "model": self.config.model_name,
            "resolved_model": resolve_model_reference(
                self.config.model_name,
                self.config.model_cache_dir,
            ),
            "speaker_enabled": self.config.speaker_enabled,
            "speaker_model": str(self.config.speaker_model_path),
            "fallback_to_deepseek": self.config.fallback_to_deepseek,
        }

    def close(self) -> None:
        self._client.close()
        with self._service_lock:
            process = self._process
            self._process = None
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
            if self._log_handle is not None:
                self._log_handle.close()
                self._log_handle = None

    def _fallback_or_raise(self, wav_bytes: bytes, reason: str) -> SpeechObservation:
        if self.config.fallback_to_deepseek and self.fallback is not None:
            logger.warning("SenseVoice unavailable; using DeepSeek ASR: %s", reason)
            return SpeechObservation.from_text(
                self.fallback.transcribe(wav_bytes),
                provider="deepseek-fallback",
            )
        raise SpeechInputError(reason)

    def _ensure_service(self) -> bool:
        with self._service_lock:
            if self._is_healthy():
                return True
            if not self.config.autostart:
                return False
            if self._process is not None and self._process.poll() is None:
                return self._wait_for_health()
            python = self.config.python_executable
            script = self.config.service_script
            if (
                python is None
                or script is None
                or not python.is_file()
                or not script.is_file()
            ):
                logger.warning(
                    "SenseVoice autostart paths are invalid: python=%s script=%s",
                    python,
                    script,
                )
                return False
            log_path = Path("data/logs/sensevoice-service.log").resolve()
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_handle = log_path.open("ab", buffering=0)
            creationflags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            )
            command = [
                str(python),
                str(script),
                "--host",
                "127.0.0.1",
                "--port",
                str(_url_port(self.config.service_url)),
                "--model",
                resolve_model_reference(
                    self.config.model_name,
                    self.config.model_cache_dir,
                ),
                "--model-cache",
                str(self.config.model_cache_dir),
                "--language",
                self.config.language,
                "--device",
                self.config.device,
            ]
            if self.config.speaker_enabled:
                command.extend(
                    [
                        "--speaker-model",
                        str(self.config.speaker_model_path),
                        "--speaker-db",
                        str(self.config.speaker_database_path),
                        "--speaker-threshold",
                        str(self.config.speaker_threshold),
                        "--speaker-initial-ttl-days",
                        str(self.config.speaker_initial_ttl_days),
                    ]
                )
            environment = os.environ.copy()
            environment["MODELSCOPE_CACHE"] = str(self.config.model_cache_dir)
            environment["HF_HOME"] = str(
                self.config.model_cache_dir.parent / "huggingface"
            )
            self._process = subprocess.Popen(
                command,
                cwd=script.parent.parent,
                env=environment,
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            return self._wait_for_health()

    def _wait_for_health(self) -> bool:
        for _ in range(240):
            if self._is_healthy():
                return True
            if self._process is not None and self._process.poll() is not None:
                logger.warning(
                    "SenseVoice service exited with code %s",
                    self._process.returncode,
                )
                return False
            time.sleep(0.25)
        logger.warning("SenseVoice service did not become healthy")
        return False

    def _is_healthy(self) -> bool:
        try:
            response = self._client.get(
                f"{self.config.service_url}/health",
                timeout=0.8,
            )
            return response.status_code == 200
        except httpx.HTTPError:
            return False


def resolve_model_reference(name: str, cache_dir: Path) -> str:
    """Map a ModelScope id such as ``iic/SenseVoiceSmall`` to a loadable path.

    FunASR 1.4 refuses ids that carry an ``org/`` prefix ("model ... is not
    registered"), but the downloaded snapshot it already cached is loadable by
    path. The configured value stays human readable; only the sidecar command
    uses the resolved directory.
    """

    candidate = Path(name).expanduser()
    if candidate.exists() or "/" not in name:
        return name
    org, _, repo = name.partition("/")
    snapshots = cache_dir / "models" / f"{org}--{repo}" / "snapshots"
    if not snapshots.is_dir():
        return name
    revisions = sorted(
        (item for item in snapshots.iterdir() if item.is_dir()),
        key=lambda item: item.stat().st_mtime,
    )
    return str(revisions[-1]) if revisions else name


def _clean_metadata(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().casefold()
    return cleaned or None


def _url_port(url: str) -> int:
    parsed = httpx.URL(url)
    return parsed.port or 8766


def _optional_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().casefold()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return None
