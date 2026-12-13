"""Official DeepSeek Harness SDK integration."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Self

from .config import AppConfig
from .errors import DshRuntimeError
from .session_store import SessionRecord, SessionStore

logger = logging.getLogger(__name__)


class DshAgentBridge:
    """Drive a persistent DSH Session through the official Python SDK."""

    def __init__(
        self,
        config: AppConfig,
        *,
        session_store: SessionStore | None = None,
        harness_factory: Any | None = None,
    ):
        self.config = config
        self.sessions = session_store or SessionStore(config.sessions_path)
        self._harness_factory = harness_factory
        self._harnesses: dict[str, Any] = {}
        self._handles: dict[str, Any] = {}
        self._lock = threading.RLock()

    def _create_harness(self, environment: dict[str, str]) -> Any:
        if self._harness_factory is not None:
            return self._harness_factory(self.config)
        try:
            from deepseek_harness import DeepSeekHarness
        except ImportError as exc:
            raise DshRuntimeError(
                "The DeepSeek Harness Python SDK is not installed. "
                "Install the local SDK from python/sdk."
            ) from exc

        workspace = (
            self.config.dsh.workspace or self.config.storage.data_dir / "workspace"
        )
        workspace.mkdir(parents=True, exist_ok=True)
        return DeepSeekHarness(
            dsh_home=str(self.config.dsh.home),
            dsh_bin=str(self.config.dsh.bin) if self.config.dsh.bin else None,
            profile=self.config.dsh.profile,
            patches=[str(path) for path in self.config.dsh.patches],
            cwd=str(workspace),
            provider=self.config.dsh.provider,
            model=self.config.deepseek.model,
            base_url=self.config.deepseek.chat_base_url,
            api_key=self.config.deepseek.api_key,
            env=environment,
        )

    def _environment(self, user_id: str | None = None) -> dict[str, str]:
        environment = dict(os.environ)
        user_id = user_id or self.config.identity.user_id
        is_default_user = user_id == self.config.identity.user_id
        safe_user_id = _safe_identity(user_id)
        path_entries: list[str] = []
        if self.config.dsh.node_dir is not None:
            node_dir = self.config.dsh.node_dir
            path_entries.append(str(_node_bin_directory(node_dir)))
            environment["DSH_NODE_DIR"] = str(node_dir)
        if self.config.dsh.bin is not None:
            path_entries.insert(0, str(self.config.dsh.bin.parent))
        current_path = environment.get("PATH", "")
        if path_entries:
            environment["PATH"] = os.pathsep.join((*path_entries, current_path))
        # The parent shell may export its own DSH_HOME; every child runtime and
        # plugin keeps using the gateway's home so the @dsh-voice bundles load.
        environment["DSH_HOME"] = str(self.config.dsh.home)
        memory_file = self.config.dsh.memory_file
        if memory_file is not None:
            memory_file.parent.mkdir(parents=True, exist_ok=True)
            environment["DSH_MEMORY_FILE_PATH"] = str(
                memory_file
                if is_default_user
                else memory_file.parent / f"{safe_user_id}.jsonl"
            )
        environment["DSH_PHONE_MAC"] = (
            (self.config.presence.phone_mac or "") if is_default_user else ""
        )
        environment["DSH_PHONE_IP"] = (
            (self.config.presence.phone_ip or "") if is_default_user else ""
        )
        environment["DSH_PRESENCE_DB"] = str(self.config.presence.database_path)
        environment["DSH_PRESENCE_PROVIDER"] = self.config.presence.provider
        environment["DSH_PRESENCE_COMMAND"] = json.dumps(
            self.config.presence.command,
            ensure_ascii=False,
        )
        environment["DSH_PRESENCE_POLL_SECONDS"] = str(
            self.config.presence.poll_interval_seconds
        )
        environment["DSH_PRESENCE_GRACE_SECONDS"] = str(
            self.config.presence.absence_grace_seconds
        )
        environment["DSH_PRESENCE_TIME_ZONE"] = self.config.dsh.time_zone
        environment["DSH_PRESENCE_STALE_AS_PRESENT"] = (
            "1" if self.config.presence.stale_counts_as_present else "0"
        )
        identity = self.config.identity_fusion
        identity.database_path.parent.mkdir(parents=True, exist_ok=True)
        environment["DSH_IDENTITY_ENABLED"] = (
            "1" if identity.enabled and is_default_user else "0"
        )
        environment["DSH_IDENTITY_DB"] = str(identity.database_path)
        environment["DSH_IDENTITY_TIME_ZONE"] = self.config.dsh.time_zone
        environment["DSH_IDENTITY_REVIEW_HOUR"] = str(identity.review_hour)
        environment["DSH_IDENTITY_REVIEW_MINUTE"] = str(identity.review_minute)
        environment["DSH_IDENTITY_POLL_SECONDS"] = str(identity.poll_seconds)
        environment["DSH_IDENTITY_WINDOW_DAYS"] = str(identity.window_days)
        environment["DSH_IDENTITY_COOCCURRENCE_SECONDS"] = str(
            identity.cooccurrence_seconds
        )
        environment["DSH_IDENTITY_ARRIVAL_SECONDS"] = str(identity.arrival_seconds)
        environment["DSH_IDENTITY_DEPARTURE_SECONDS"] = str(
            identity.departure_seconds
        )
        environment["DSH_IDENTITY_BIND_THRESHOLD"] = str(identity.bind_threshold)
        environment["DSH_IDENTITY_REJECT_THRESHOLD"] = str(identity.reject_threshold)
        environment["DSH_IDENTITY_SUPPORT_REVIEWS"] = str(identity.support_reviews)
        environment["DSH_IDENTITY_REJECT_REVIEWS"] = str(identity.reject_reviews)
        environment["DSH_IDENTITY_PROBABILITY_SMOOTHING"] = str(
            identity.probability_smoothing
        )
        environment["DSH_IDENTITY_MAX_PAIRS"] = str(identity.max_pairs)
        environment["DSH_IDENTITY_REQUEST_TIMEOUT_SECONDS"] = str(
            identity.request_timeout_seconds
        )
        environment["DSH_MEMORY_CLOUD_URL"] = self.config.memory_cloud.url or ""
        environment["DSH_MEMORY_CLOUD_TOKEN"] = self.config.memory_cloud.token or ""
        environment["DSH_MEMORY_CLOUD_NAMESPACE"] = (
            self.config.memory_cloud.namespace
            if is_default_user
            else f"{self.config.memory_cloud.namespace}:{safe_user_id}"
        )
        environment["DSH_MEMORY_SYNC_DEVICE_ID"] = (
            self.config.memory_cloud.device_id
            if is_default_user
            else f"{self.config.memory_cloud.device_id}:{safe_user_id}"
        )
        sync_state_path = (
            self.config.memory_cloud.state_database_path
            if is_default_user
            else self.config.memory_cloud.state_database_path.parent
            / f"{safe_user_id}.sqlite"
        )
        sync_state_path.parent.mkdir(parents=True, exist_ok=True)
        environment["DSH_MEMORY_SYNC_STATE_DB"] = str(sync_state_path)
        environment["DSH_MEMORY_SYNC_IDLE_MINUTES"] = str(
            self.config.memory_cloud.idle_minutes
        )
        environment["DSH_MEMORY_SYNC_POLL_SECONDS"] = str(
            self.config.memory_cloud.poll_seconds
        )
        environment["DSH_MEMORY_SYNC_TIMEOUT_SECONDS"] = str(
            self.config.memory_cloud.request_timeout_seconds
        )
        environment["DSH_MEMORY_SYNC_MIN_OBSERVATION_CHARS"] = str(
            self.config.memory_cloud.min_observation_chars
        )
        brain_dir = (
            self.config.agent_brain.data_dir
            if is_default_user
            else self.config.agent_brain.data_dir / "users" / safe_user_id
        )
        if self.config.agent_brain.enabled:
            brain_dir.mkdir(parents=True, exist_ok=True)
        environment["DSH_AGENT_BRAIN_DIR"] = (
            str(brain_dir) if self.config.agent_brain.enabled else ""
        )
        # The agent's own identity is global; only the per-speaker memory is
        # routed, so a new voiceprint still knows it is 一哥.
        environment["DSH_AGENT_BRAIN_GLOBAL_DIR"] = (
            str(self.config.agent_brain.data_dir)
            if self.config.agent_brain.enabled
            else ""
        )
        environment["DSH_AGENT_EVOLUTION_ENABLED"] = (
            "1" if self.config.agent_brain.evolution_enabled else "0"
        )
        environment["DSH_AGENT_EVOLUTION_IDLE_MINUTES"] = str(
            self.config.agent_brain.evolution_idle_minutes
        )
        environment["DSH_AGENT_EVOLUTION_MIN_TURNS"] = str(
            self.config.agent_brain.evolution_min_turns
        )
        environment["DSH_AGENT_EVOLUTION_POLL_SECONDS"] = str(
            self.config.agent_brain.evolution_poll_seconds
        )
        environment["DSH_AGENT_DEEP_DREAM_HOUR"] = str(
            self.config.agent_brain.deep_dream_hour
        )
        environment["DSH_AGENT_DEEP_DREAM_MINUTE"] = str(
            self.config.agent_brain.deep_dream_minute
        )
        environment["DSH_AGENT_EMBEDDING_SERVICE_URL"] = (
            self.config.agent_brain.embedding_service_url
        )
        environment["DSH_AGENT_EMBEDDING_MODEL"] = (
            self.config.agent_brain.embedding_model
        )
        environment["DSH_AGENT_REQUEST_TIMEOUT_SECONDS"] = str(
            self.config.agent_brain.request_timeout_seconds
        )
        environment["DSH_AGENT_MAX_REVIEW_CHARS"] = str(
            self.config.agent_brain.max_review_chars
        )
        environment["DEEPSEEK_CHAT_BASE_URL"] = self.config.deepseek.chat_base_url
        environment["DEEPSEEK_MODEL"] = self.config.deepseek.model
        environment.setdefault("DSH_XIAOZHI_ENABLED", "1")
        port = environment.get("DSH_ESP32_PORT", "8780").strip() or "8780"
        environment.setdefault(
            "DSH_XIAOZHI_GATEWAY_URL",
            f"http://127.0.0.1:{port}",
        )
        return environment

    def _preflight_memory_sync(self, environment: dict[str, str]) -> None:
        cloud = self.config.memory_cloud
        if not cloud.enabled or not cloud.preflight_sync:
            return
        project_root = Path(__file__).resolve().parents[2]
        cli = project_root / "plugins" / "dsh-memory-sync" / "bin" / "sync.js"
        if not cli.is_file():
            message = f"Memory sync CLI not found: {cli}"
            if cloud.fail_on_preflight_error:
                raise DshRuntimeError(message)
            logger.warning(message)
            return
        node = _node_executable(self.config.dsh.node_dir)
        try:
            result = subprocess.run(
                [str(node), str(cli), "--once", "--apply"],
                cwd=project_root,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=cloud.request_timeout_seconds + 10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            message = f"Memory preflight sync failed: {exc}"
            if cloud.fail_on_preflight_error:
                raise DshRuntimeError(message) from exc
            logger.warning(message)
            return
        if result.returncode != 0:
            message = (
                "Memory preflight sync failed: "
                f"{result.stderr.strip() or result.stdout.strip()}"
            )
            if cloud.fail_on_preflight_error:
                raise DshRuntimeError(message)
            logger.warning(message)
            return
        logger.info("Memory preflight sync: %s", result.stdout.strip())

    def start(self) -> None:
        with self._lock:
            self._ensure_harness_locked(self.config.identity.user_id)

    def _ensure_harness_locked(self, user_id: str) -> Any:
        harness = self._harnesses.get(user_id)
        if harness is not None:
            return harness
        environment = self._environment(user_id)
        self._preflight_memory_sync(environment)
        harness = self._create_harness(environment)
        try:
            harness.start()
        except Exception as exc:
            self._reset_harness_locked(user_id)
            raise DshRuntimeError(
                f"Cannot start DeepSeek Harness: {exc}"
            ) from exc
        self._harnesses[user_id] = harness
        return harness

    def _reset_harness_locked(self, user_id: str | None = None) -> None:
        """Drop a failed harness so the next turn can resume from Session storage."""

        target = self.config.identity.user_id if user_id is None else user_id
        harness = self._harnesses.pop(target, None)
        self._handles.pop(target, None)
        if harness is None:
            return
        try:
            harness.close()
        except Exception as exc:  # noqa: BLE001 - recovery must not mask the turn error
            logger.warning("Failed to close the broken DSH runtime: %s", exc)

    def ask(self, text: str) -> str:
        """Run one real DSH turn and return its final assistant text."""

        return self._ask(text, self.config.identity.user_id)

    def ask_for_speaker(self, text: str, speaker_id: str) -> str:
        """Run a turn in the registered speaker's isolated DSH Session."""

        return self._ask(text, speaker_id)

    def _ask(self, text: str, user_id: str) -> str:
        prompt = text.strip()
        if not prompt:
            raise DshRuntimeError("Refusing to send an empty prompt to DSH.")
        with self._lock:
            harness = self._ensure_harness_locked(user_id)
            device_id = self.config.identity.device_id
            handle = self._handles.get(user_id)
            if handle is None:
                record = self.sessions.get(user_id)
                if record is None:
                    record = SessionRecord(
                        user_id=user_id,
                        session_id=f"voice-{uuid.uuid4().hex}",
                        created_at=_now_ms(),
                        updated_at=_now_ms(),
                        devices=(device_id,),
                    )
                    self.sessions.put(record)
                    handle = harness.start_session(record.session_id)
                else:
                    try:
                        handle = harness.resume_session(record.session_id)
                    except Exception as exc:
                        raise DshRuntimeError(
                            "Could not resume DSH Session "
                            f"{record.session_id!r}. The mapping was preserved to avoid "
                            "silently losing conversation history."
                        ) from exc
                    self.sessions.record_device(user_id, device_id)
                self._handles[user_id] = handle
            try:
                result = handle.run(
                    prompt,
                    time_zone=self.config.dsh.time_zone,
                )
            except Exception as exc:
                self._reset_harness_locked(user_id)
                raise DshRuntimeError(f"DSH turn failed: {exc}") from exc
            response = getattr(result, "final_response", "")
            if not isinstance(response, str) or not response.strip():
                self._reset_harness_locked(user_id)
                raise DshRuntimeError(
                    "DSH completed without assistant text. Check the runtime log."
                )
            return response.strip()

    def close(self) -> None:
        with self._lock:
            harnesses = list(self._harnesses.values())
            self._harnesses.clear()
            self._handles.clear()
            first_error: Exception | None = None
            for harness in harnesses:
                try:
                    harness.close()
                except Exception as exc:  # noqa: BLE001 - close every runtime
                    first_error = first_error or exc
            if first_error is not None:
                raise DshRuntimeError(
                    f"Cannot close DeepSeek Harness cleanly: {first_error}"
                ) from first_error

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()


def _now_ms() -> int:
    return int(time.time() * 1000)


def _safe_identity(value: str) -> str:
    """Filesystem-safe identity that never collides for distinct inputs."""

    cleaned = "".join(
        character if character.isalnum() or character in {"-", "_"} else "-"
        for character in value
    ).strip("-_")
    if cleaned == value.strip() and cleaned:
        return cleaned[:80]
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:8]
    return f"{cleaned[:64] or 'user'}-{digest}"


def _node_bin_directory(node_dir: Path) -> Path:
    """Return the directory that contains the platform's node executable."""

    bin_dir = node_dir / "bin"
    if (bin_dir / "node").is_file() or (bin_dir / "node.exe").is_file():
        return bin_dir
    return node_dir


def _node_executable(node_dir: Path | None) -> Path:
    if node_dir is None:
        return Path("node")
    bin_dir = _node_bin_directory(node_dir)
    for name in ("node.exe", "node"):
        candidate = bin_dir / name
        if candidate.is_file():
            return candidate
    return bin_dir / ("node.exe" if os.name == "nt" else "node")
