"""Configuration loading with explicit environment overrides."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .errors import ConfigurationError


class DeepSeekConfig(BaseModel):
    """DeepSeek API settings used by the voice gateway."""

    model_config = ConfigDict(extra="forbid")

    # Speech APIs use the native DeepSeek API root. DSH's built-in
    # deepseek-official adapter uses the Anthropic-compatible root.
    base_url: str = "https://api.deepseek.com"
    chat_base_url: str = "https://api.deepseek.com/anthropic"
    api_key: str | None = None
    model: str = "deepseek-flash"
    request_timeout_seconds: float = Field(default=120.0, gt=1, le=600)
    tts_voice: Literal["stella", "tide"] = "stella"

    @field_validator("base_url", "chat_base_url")
    @classmethod
    def _strip_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            raise ValueError("DeepSeek base URLs must not be empty")
        return value


class DoubaoSpeechConfig(BaseModel):
    """Volcengine Doubao Seed TTS 2.0 settings."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    api_key: str | None = None
    base_url: str = "https://openspeech.bytedance.com"
    resource_id: str = "seed-tts-2.0"
    voice: str = "zh_female_vv_uranus_bigtts"
    emotion: str = "auto"
    speech_rate: int = Field(default=0, ge=-50, le=100)
    sample_rate: Literal[24000] = 24000
    user_id: str = "dsh-voice"
    request_timeout_seconds: float = Field(default=60, ge=5, le=300)

    @field_validator("base_url")
    @classmethod
    def _strip_base_url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if not normalized:
            raise ValueError("Doubao base_url must not be empty")
        return normalized

    @property
    def usable(self) -> bool:
        return self.enabled and bool(self.api_key)


class SpeechInputConfig(BaseModel):
    """ASR provider settings for local SenseVoice or DeepSeek fallback."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["deepseek", "sensevoice"] = "deepseek"
    service_url: str = "http://127.0.0.1:8766"
    autostart: bool = True
    python_executable: Path | None = None
    service_script: Path | None = None
    model_name: str = "iic/SenseVoiceSmall"
    model_cache_dir: Path = Path("E:/dsharness/models")
    speaker_enabled: bool = True
    speaker_model_path: Path = Path(
        "E:/dsharness/models/wespeaker_zh_cnceleb_resnet34.onnx"
    )
    speaker_database_path: Path = Path("data/speakers/profiles.sqlite")
    speaker_threshold: float = Field(default=0.6, ge=0, le=0.99)
    # Below this length the embedding is too unstable to identify anyone, so
    # a short "嗯"/"好呀" must not create a new speaker profile.
    speaker_min_seconds: float = Field(default=2.0, ge=0.0, le=10.0)
    speaker_initial_ttl_days: int = Field(default=3, ge=1, le=90)
    language: Literal["auto", "zh", "yue", "en", "ja", "ko", "nospeech"] = "auto"
    device: Literal["cpu", "cuda:0"] = "cpu"
    request_timeout_seconds: float = Field(default=90, ge=5, le=300)
    fallback_to_deepseek: bool = True

    @field_validator("service_url")
    @classmethod
    def _strip_service_url(cls, value: str) -> str:
        normalized = value.strip().rstrip("/")
        if not normalized:
            raise ValueError("speech_input.service_url must not be empty")
        return normalized


class DshConfig(BaseModel):
    """DeepSeek Harness launch and routing settings."""

    model_config = ConfigDict(extra="forbid")

    home: Path
    bin: Path | None = None
    node_dir: Path | None = None
    profile: str = "sdk"
    provider: str = "deepseek-official"
    time_zone: str = "Asia/Shanghai"
    workspace: Path | None = None
    patches: list[Path] = Field(default_factory=list)
    memory_file: Path | None = None


class IdentityConfig(BaseModel):
    """Stable user and device identities for session routing."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(default="local-user", min_length=1, max_length=128)
    device_id: str = Field(default="aigo-t60", min_length=1, max_length=128)
    # Route each recognised voiceprint to its own DSH session and Agent Brain
    # directory. Useful for several people on one device; for a single owner it
    # hides the existing long-term memory behind an empty per-speaker profile.
    speaker_routing: bool = True
    # Voiceprints that belong to this device's owner. They keep using user_id's
    # session and memory, so the owner's history and称呼 survive spoofing-free
    # re-enrolment of their own voice.
    owner_speaker_ids: list[str] = Field(default_factory=list)


class PresenceConfig(BaseModel):
    """Phone home-network presence and personal-context plugin settings."""

    model_config = ConfigDict(extra="forbid")

    phone_mac: str | None = None
    phone_ip: str | None = None
    provider: Literal["auto", "windows-neighbor", "command"] = "windows-neighbor"
    command: list[str] = Field(default_factory=list)
    database_path: Path = Path("data/presence/presence.sqlite")
    poll_interval_seconds: float = Field(default=15, ge=2, le=300)
    absence_grace_seconds: float = Field(default=180, ge=10, le=3600)
    stale_counts_as_present: bool = False

    @field_validator("phone_mac")
    @classmethod
    def _canonical_mac(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        compact = re.sub(r"[^0-9A-Fa-f]", "", value).upper()
        if len(compact) != 12:
            raise ValueError("phone_mac must contain exactly 12 hexadecimal digits")
        return ":".join(compact[index : index + 2] for index in range(0, 12, 2))

    @field_validator("phone_ip")
    @classmethod
    def _canonical_ip(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        try:
            return str(ipaddress.IPv4Address(value.strip()))
        except ipaddress.AddressValueError as exc:
            raise ValueError("phone_ip must be a valid IPv4 address") from exc

    @property
    def identity(self) -> str | None:
        return self.phone_mac or self.phone_ip


class MemoryCloudConfig(BaseModel):
    """Cloud sharing settings for the knowledge-graph memory file."""

    model_config = ConfigDict(extra="forbid")

    url: str | None = None
    token: str | None = None
    namespace: str = "local-user"
    device_id: str = "aigo-t60-pc"
    state_database_path: Path = Path("data/memory-sync/state.sqlite")
    idle_minutes: float = Field(default=5, ge=1, le=120)
    poll_seconds: float = Field(default=30, ge=5, le=600)
    request_timeout_seconds: float = Field(default=20, ge=2, le=120)
    min_observation_chars: int = Field(default=4, ge=0, le=200)
    preflight_sync: bool = True
    fail_on_preflight_error: bool = False

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.token)


class IdentityFusionConfig(BaseModel):
    """Nightly mobile-device to voice-profile ownership inference."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    database_path: Path = Path("data/identity/identity.sqlite")
    review_hour: int = Field(default=2, ge=0, le=23)
    review_minute: int = Field(default=0, ge=0, le=59)
    poll_seconds: float = Field(default=60, ge=10, le=3600)
    window_days: int = Field(default=30, ge=1, le=365)
    cooccurrence_seconds: float = Field(default=600, ge=10, le=86_400)
    arrival_seconds: float = Field(default=900, ge=10, le=86_400)
    departure_seconds: float = Field(default=900, ge=10, le=86_400)
    bind_threshold: float = Field(default=0.82, ge=0, le=1)
    reject_threshold: float = Field(default=0.25, ge=0, le=1)
    support_reviews: int = Field(default=3, ge=1, le=30)
    reject_reviews: int = Field(default=2, ge=1, le=30)
    probability_smoothing: float = Field(default=0.65, ge=0, le=1)
    max_pairs: int = Field(default=40, ge=1, le=500)
    request_timeout_seconds: float = Field(default=60, ge=5, le=300)


class TranscriptConfig(BaseModel):
    """ASR cleanup and intent extraction before the Agent sees a prompt."""

    model_config = ConfigDict(extra="forbid")

    cleanup_enabled: bool = True
    semantic_refinement: bool = True
    min_refine_chars: int = Field(default=4, ge=1, le=200)
    max_tokens: int = Field(default=512, ge=64, le=4096)
    request_timeout_seconds: float = Field(default=20.0, ge=2, le=120)


class TurnDetectionConfig(BaseModel):
    """Pipecat semantic end-of-turn and per-user timing adaptation."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    service_url: str = "http://127.0.0.1:8765"
    autostart: bool = True
    python_executable: Path | None = None
    service_script: Path | None = None
    complete_threshold: float = Field(default=0.55, ge=0.05, le=0.99)
    probe_after_ms: int = Field(default=300, ge=100, le=2000)
    complete_after_silence_ms: int = Field(default=650, ge=200, le=3000)
    check_interval_ms: int = Field(default=250, ge=100, le=2000)
    max_wait_ms: int = Field(default=3500, ge=500, le=10_000)
    fallback_silence_ms: int = Field(default=1400, ge=300, le=5000)
    profile_database_path: Path = Path("data/speech/profile.sqlite")
    personalization_enabled: bool = True
    continuation_window_seconds: float = Field(default=8.0, ge=1, le=60)
    request_timeout_seconds: float = Field(default=5.0, ge=1, le=30)


class AgentBrainConfig(BaseModel):
    """Self-evolution, tiered memory, and Markdown knowledge settings."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    data_dir: Path = Path("data/agent-brain")
    evolution_enabled: bool = True
    evolution_idle_minutes: float = Field(default=10, ge=1, le=1440)
    evolution_min_turns: int = Field(default=6, ge=1, le=200)
    evolution_poll_seconds: float = Field(default=30, ge=5, le=3600)
    deep_dream_hour: int = Field(default=23, ge=0, le=23)
    deep_dream_minute: int = Field(default=55, ge=0, le=59)
    embedding_service_url: str = "http://127.0.0.1:8765"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    request_timeout_seconds: float = Field(default=60, ge=5, le=300)
    max_review_chars: int = Field(default=16_000, ge=2_000, le=100_000)


class AudioConfig(BaseModel):
    """Bluetooth endpoint, endpointing, and playback settings."""

    model_config = ConfigDict(extra="forbid")

    input_name: str = "aigo T60"
    output_name: str | None = None
    input_sample_rate: int = Field(default=0, ge=0, le=192_000)
    output_sample_rate: int = Field(default=0, ge=0, le=192_000)
    block_ms: int = Field(default=30, ge=10, le=100)
    capture_mode: Literal["auto", "manual"] = "auto"
    silence_ms: int = Field(default=900, ge=300, le=5000)
    min_speech_ms: int = Field(default=300, ge=100, le=5000)
    max_utterance_seconds: float = Field(default=120, gt=1, le=600)
    vad_threshold: float = Field(default=0.018, gt=0.0001, lt=0.5)
    pre_roll_ms: int = Field(default=300, ge=0, le=2000)
    playback_gain: float = Field(default=1.0, gt=0, le=4)
    barge_in_enabled: bool = True
    barge_in_threshold: float = Field(default=0.035, gt=0.0001, lt=0.5)
    barge_in_speech_ms: int = Field(default=180, ge=60, le=1000)
    barge_in_grace_ms: int = Field(default=200, ge=0, le=2000)


class StorageConfig(BaseModel):
    """Durable local state locations."""

    model_config = ConfigDict(extra="forbid")

    data_dir: Path = Path("data")
    keep_recordings: bool = False


class AppConfig(BaseModel):
    """Complete gateway configuration."""

    model_config = ConfigDict(extra="forbid")

    deepseek: DeepSeekConfig = Field(default_factory=DeepSeekConfig)
    doubao_tts: DoubaoSpeechConfig = Field(default_factory=DoubaoSpeechConfig)
    speech_input: SpeechInputConfig = Field(default_factory=SpeechInputConfig)
    dsh: DshConfig
    identity: IdentityConfig = Field(default_factory=IdentityConfig)
    presence: PresenceConfig = Field(default_factory=PresenceConfig)
    memory_cloud: MemoryCloudConfig = Field(default_factory=MemoryCloudConfig)
    identity_fusion: IdentityFusionConfig = Field(default_factory=IdentityFusionConfig)
    transcript: TranscriptConfig = Field(default_factory=TranscriptConfig)
    turn_detection: TurnDetectionConfig = Field(default_factory=TurnDetectionConfig)
    agent_brain: AgentBrainConfig = Field(default_factory=AgentBrainConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)

    @property
    def sessions_path(self) -> Path:
        return self.storage.data_dir / "sessions.json"

    @property
    def recordings_path(self) -> Path:
        return self.storage.data_dir / "recordings"

    def ensure_directories(self) -> None:
        self.storage.data_dir.mkdir(parents=True, exist_ok=True)
        self.dsh.home.mkdir(parents=True, exist_ok=True)
        self.recordings_path.mkdir(parents=True, exist_ok=True)
        self.presence.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.memory_cloud.state_database_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        self.identity_fusion.database_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        self.speech_input.speaker_database_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        if self.dsh.workspace is not None:
            self.dsh.workspace.mkdir(parents=True, exist_ok=True)


def load_dotenv(path: Path) -> dict[str, str]:
    """Read a small .env file without mutating the process environment."""

    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        value = raw_value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def _env_value(
    key: str,
    dotenv: dict[str, str],
    *,
    default: str | None = None,
) -> str | None:
    return os.environ.get(key, dotenv.get(key, default))


def _path(
    value: str | Path | None,
    *,
    base_dir: Path,
    resolve_symlinks: bool = True,
) -> Path | None:
    if value is None or str(value).strip() == "":
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve() if resolve_symlinks else path.absolute()


def _set_if_present(
    target: dict[str, object],
    key: str,
    value: str | None,
) -> None:
    if value is not None:
        target[key] = value


def load_config(path: str | Path | None = None) -> AppConfig:
    """Load TOML and apply DSH_VOICE_* environment overrides."""

    config_path = (
        Path(path or os.environ.get("DSH_VOICE_CONFIG") or Path.cwd() / "config.toml")
        .expanduser()
        .resolve()
    )
    base_dir = config_path.parent
    dotenv = load_dotenv(base_dir / ".env")

    source_path = config_path
    if not source_path.is_file():
        example = base_dir / "config.example.toml"
        if not example.is_file():
            raise ConfigurationError(
                f"Configuration not found: {source_path}. "
                "Copy config.example.toml to config.toml."
            )
        source_path = example

    try:
        raw = tomllib.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(f"Cannot read {source_path}: {exc}") from exc

    storage_raw = raw.setdefault("storage", {})
    data_dir = _path(
        _env_value(
            "DSH_VOICE_DATA_DIR", dotenv, default=storage_raw.get("data_dir", "data")
        ),
        base_dir=base_dir,
    )
    assert data_dir is not None

    dsh_raw = raw.setdefault("dsh", {})
    # DSH_HOME is also the DeepSeek Harness variable. When the gateway is
    # started from a shell that exports it, honouring it would silently point
    # the gateway at the harness home and hide every @dsh-voice plugin.
    # Precedence: DSH_VOICE_HOME > config.toml > legacy DSH_HOME.
    home_value = os.environ.get("DSH_VOICE_HOME") or dotenv.get("DSH_VOICE_HOME")
    if not home_value:
        home_value = dsh_raw.get("home")
    if not home_value:
        home_value = os.environ.get("DSH_HOME") or dotenv.get("DSH_HOME")
    if not home_value:
        home_value = data_dir / "dsh-home"
    dsh_home = _path(home_value, base_dir=base_dir)
    assert dsh_home is not None
    dsh_bin = _path(
        _env_value("DSH_BIN", dotenv, default=dsh_raw.get("bin")),
        base_dir=base_dir,
    )
    workspace = _path(
        _env_value("DSH_VOICE_WORKSPACE", dotenv, default=dsh_raw.get("workspace")),
        base_dir=base_dir,
    )
    node_dir = _path(
        _env_value("DSH_NODE_DIR", dotenv, default=dsh_raw.get("node_dir")),
        base_dir=base_dir,
    )
    patches_raw = dsh_raw.get("patches", [])
    if not isinstance(patches_raw, list):
        raise ConfigurationError("dsh.patches must be an array of paths")
    patches = [
        resolved
        for item in patches_raw
        if (resolved := _path(item, base_dir=base_dir)) is not None
    ]
    memory_file = _path(
        _env_value(
            "DSH_MEMORY_FILE_PATH",
            dotenv,
            default=dsh_raw.get("memory_file", data_dir / "memory.jsonl"),
        ),
        base_dir=base_dir,
    )

    deepseek_raw = raw.setdefault("deepseek", {})
    _set_if_present(
        deepseek_raw,
        "api_key",
        _env_value(
            "DEEPSEEK_API_KEY",
            dotenv,
            default=deepseek_raw.get("api_key"),
        ),
    )
    _set_if_present(
        deepseek_raw,
        "base_url",
        _env_value(
            "DEEPSEEK_BASE_URL",
            dotenv,
            default=deepseek_raw.get("base_url"),
        ),
    )
    _set_if_present(
        deepseek_raw,
        "chat_base_url",
        _env_value(
            "DEEPSEEK_CHAT_BASE_URL",
            dotenv,
            default=deepseek_raw.get("chat_base_url"),
        ),
    )
    _set_if_present(
        deepseek_raw,
        "model",
        _env_value(
            "DEEPSEEK_MODEL",
            dotenv,
            default=deepseek_raw.get("model"),
        ),
    )

    doubao_raw = raw.setdefault("doubao_tts", {})
    enabled = _env_value(
        "DOUBAO_TTS_ENABLED",
        dotenv,
        default=doubao_raw.get("enabled"),
    )
    if enabled is not None:
        doubao_raw["enabled"] = str(enabled).strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    for key, environment in (
        ("api_key", "DOUBAO_API_KEY"),
        ("base_url", "DOUBAO_TTS_BASE_URL"),
        ("resource_id", "DOUBAO_RESOURCE_ID"),
        ("voice", "DOUBAO_VOICE"),
        ("emotion", "DOUBAO_EMOTION"),
        ("user_id", "DOUBAO_USER_ID"),
    ):
        _set_if_present(
            doubao_raw,
            key,
            _env_value(environment, dotenv, default=doubao_raw.get(key)),
        )
    _set_if_present(
        doubao_raw,
        "speech_rate",
        _env_value(
            "DOUBAO_SPEECH_RATE",
            dotenv,
            default=doubao_raw.get("speech_rate"),
        ),
    )
    _set_if_present(
        doubao_raw,
        "request_timeout_seconds",
        _env_value(
            "DOUBAO_REQUEST_TIMEOUT_SECONDS",
            dotenv,
            default=doubao_raw.get("request_timeout_seconds"),
        ),
    )

    speech_raw = raw.setdefault("speech_input", {})
    _set_if_present(
        speech_raw,
        "provider",
        _env_value(
            "DSH_SPEECH_INPUT_PROVIDER",
            dotenv,
            default=speech_raw.get("provider"),
        ),
    )
    _set_if_present(
        speech_raw,
        "service_url",
        _env_value(
            "DSH_SENSEVOICE_SERVICE_URL",
            dotenv,
            default=speech_raw.get("service_url"),
        ),
    )
    _set_if_present(
        speech_raw,
        "model_name",
        _env_value(
            "DSH_SENSEVOICE_MODEL",
            dotenv,
            default=speech_raw.get("model_name"),
        ),
    )
    model_cache = _path(
        _env_value(
            "DSH_SENSEVOICE_MODEL_CACHE",
            dotenv,
            default=speech_raw.get("model_cache_dir", "E:/dsharness/models"),
        ),
        base_dir=base_dir,
    )
    if model_cache is not None:
        speech_raw["model_cache_dir"] = model_cache
    for key, environment, default in (
        (
            "speaker_model_path",
            "DSH_SENSEVOICE_SPEAKER_MODEL",
            "E:/dsharness/models/wespeaker_zh_cnceleb_resnet34.onnx",
        ),
        (
            "speaker_database_path",
            "DSH_SENSEVOICE_SPEAKER_DB",
            data_dir / "speakers" / "profiles.sqlite",
        ),
    ):
        resolved = _path(
            _env_value(
                environment,
                dotenv,
                default=speech_raw.get(key, default),
            ),
            base_dir=base_dir,
        )
        if resolved is not None:
            speech_raw[key] = resolved
    enabled_value = _env_value("DSH_SENSEVOICE_SPEAKER_ENABLED", dotenv)
    if enabled_value is not None:
        speech_raw["speaker_enabled"] = enabled_value.strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    for key, environment in (
        ("speaker_threshold", "DSH_SENSEVOICE_SPEAKER_THRESHOLD"),
        ("speaker_initial_ttl_days", "DSH_SENSEVOICE_SPEAKER_INITIAL_TTL_DAYS"),
        ("speaker_min_seconds", "DSH_SENSEVOICE_SPEAKER_MIN_SECONDS"),
    ):
        _set_if_present(
            speech_raw,
            key,
            _env_value(
                environment,
                dotenv,
                default=speech_raw.get(key),
            ),
        )
    _set_if_present(
        speech_raw,
        "language",
        _env_value(
            "DSH_SENSEVOICE_LANGUAGE",
            dotenv,
            default=speech_raw.get("language"),
        ),
    )
    _set_if_present(
        speech_raw,
        "device",
        _env_value(
            "DSH_SENSEVOICE_DEVICE",
            dotenv,
            default=speech_raw.get("device"),
        ),
    )
    _set_if_present(
        speech_raw,
        "request_timeout_seconds",
        _env_value(
            "DSH_SENSEVOICE_REQUEST_TIMEOUT_SECONDS",
            dotenv,
            default=speech_raw.get("request_timeout_seconds"),
        ),
    )
    for key, environment in (
        ("autostart", "DSH_SENSEVOICE_AUTOSTART"),
        ("fallback_to_deepseek", "DSH_SENSEVOICE_FALLBACK_TO_DEEPSEEK"),
    ):
        value = _env_value(environment, dotenv)
        if value is not None:
            speech_raw[key] = value.strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }
    for key, environment in (
        ("python_executable", "DSH_SENSEVOICE_PYTHON"),
        ("service_script", "DSH_SENSEVOICE_SCRIPT"),
    ):
        resolved = _path(
            _env_value(
                environment,
                dotenv,
                default=speech_raw.get(key),
            ),
            base_dir=base_dir,
            resolve_symlinks=key != "python_executable",
        )
        if resolved is not None:
            speech_raw[key] = resolved

    identity_raw = raw.setdefault("identity", {})
    _set_if_present(
        identity_raw,
        "user_id",
        _env_value(
            "DSH_VOICE_USER_ID",
            dotenv,
            default=identity_raw.get("user_id"),
        ),
    )
    _set_if_present(
        identity_raw,
        "device_id",
        _env_value(
            "DSH_VOICE_DEVICE_ID",
            dotenv,
            default=identity_raw.get("device_id"),
        ),
    )
    owners = _env_value("DSH_VOICE_OWNER_SPEAKERS", dotenv)
    if owners is not None:
        identity_raw["owner_speaker_ids"] = [
            item.strip() for item in str(owners).split(",") if item.strip()
        ]
    speaker_routing = _env_value("DSH_VOICE_SPEAKER_ROUTING", dotenv)
    if speaker_routing is not None:
        identity_raw["speaker_routing"] = str(speaker_routing).strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

    presence_raw = raw.setdefault("presence", {})
    _set_if_present(
        presence_raw,
        "phone_mac",
        _env_value(
            "DSH_PHONE_MAC",
            dotenv,
            default=presence_raw.get("phone_mac"),
        ),
    )
    _set_if_present(
        presence_raw,
        "phone_ip",
        _env_value(
            "DSH_PHONE_IP",
            dotenv,
            default=presence_raw.get("phone_ip"),
        ),
    )
    _set_if_present(
        presence_raw,
        "provider",
        _env_value(
            "DSH_PRESENCE_PROVIDER",
            dotenv,
            default=presence_raw.get("provider"),
        ),
    )
    command_json = _env_value("DSH_PRESENCE_COMMAND", dotenv)
    if command_json:
        try:
            command = json.loads(command_json)
        except json.JSONDecodeError as exc:
            raise ConfigurationError(
                "DSH_PRESENCE_COMMAND must be a JSON string array"
            ) from exc
        if not isinstance(command, list) or not all(
            isinstance(item, str) for item in command
        ):
            raise ConfigurationError("DSH_PRESENCE_COMMAND must be a JSON string array")
        presence_raw["command"] = command
    presence_database = _path(
        _env_value(
            "DSH_PRESENCE_DB",
            dotenv,
            default=presence_raw.get(
                "database_path",
                data_dir / "presence" / "presence.sqlite",
            ),
        ),
        base_dir=base_dir,
    )
    if presence_database is not None:
        presence_raw["database_path"] = presence_database
    _set_if_present(
        presence_raw,
        "poll_interval_seconds",
        _env_value(
            "DSH_PRESENCE_POLL_SECONDS",
            dotenv,
            default=presence_raw.get("poll_interval_seconds"),
        ),
    )
    _set_if_present(
        presence_raw,
        "absence_grace_seconds",
        _env_value(
            "DSH_PRESENCE_GRACE_SECONDS",
            dotenv,
            default=presence_raw.get("absence_grace_seconds"),
        ),
    )
    stale_value = _env_value("DSH_PRESENCE_STALE_AS_PRESENT", dotenv)
    if stale_value is not None:
        presence_raw["stale_counts_as_present"] = stale_value.strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

    memory_cloud_raw = raw.setdefault("memory_cloud", {})
    _set_if_present(
        memory_cloud_raw,
        "url",
        _env_value(
            "DSH_MEMORY_CLOUD_URL",
            dotenv,
            default=memory_cloud_raw.get("url"),
        ),
    )
    _set_if_present(
        memory_cloud_raw,
        "token",
        _env_value(
            "DSH_MEMORY_CLOUD_TOKEN",
            dotenv,
            default=memory_cloud_raw.get("token"),
        ),
    )
    _set_if_present(
        memory_cloud_raw,
        "namespace",
        _env_value(
            "DSH_MEMORY_CLOUD_NAMESPACE",
            dotenv,
            default=memory_cloud_raw.get("namespace"),
        ),
    )
    _set_if_present(
        memory_cloud_raw,
        "device_id",
        _env_value(
            "DSH_MEMORY_SYNC_DEVICE_ID",
            dotenv,
            default=memory_cloud_raw.get("device_id"),
        ),
    )
    memory_sync_state = _path(
        _env_value(
            "DSH_MEMORY_SYNC_STATE_DB",
            dotenv,
            default=memory_cloud_raw.get(
                "state_database_path",
                data_dir / "memory-sync" / "state.sqlite",
            ),
        ),
        base_dir=base_dir,
    )
    if memory_sync_state is not None:
        memory_cloud_raw["state_database_path"] = memory_sync_state
    for key, environment in (
        ("idle_minutes", "DSH_MEMORY_SYNC_IDLE_MINUTES"),
        ("poll_seconds", "DSH_MEMORY_SYNC_POLL_SECONDS"),
        ("request_timeout_seconds", "DSH_MEMORY_SYNC_TIMEOUT_SECONDS"),
        ("min_observation_chars", "DSH_MEMORY_SYNC_MIN_OBSERVATION_CHARS"),
    ):
        _set_if_present(
            memory_cloud_raw,
            key,
            _env_value(
                environment,
                dotenv,
                default=memory_cloud_raw.get(key),
            ),
        )
    preflight_value = _env_value("DSH_MEMORY_SYNC_PREFLIGHT", dotenv)
    if preflight_value is not None:
        memory_cloud_raw["preflight_sync"] = preflight_value.strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    fail_value = _env_value("DSH_MEMORY_SYNC_FAIL_ON_PREFLIGHT_ERROR", dotenv)
    if fail_value is not None:
        memory_cloud_raw["fail_on_preflight_error"] = fail_value.strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

    identity_raw = raw.setdefault("identity_fusion", {})
    identity_db = _path(
        _env_value(
            "DSH_IDENTITY_DB",
            dotenv,
            default=identity_raw.get(
                "database_path",
                data_dir / "identity" / "identity.sqlite",
            ),
        ),
        base_dir=base_dir,
    )
    if identity_db is not None:
        identity_raw["database_path"] = identity_db
    enabled_value = _env_value("DSH_IDENTITY_ENABLED", dotenv)
    if enabled_value is not None:
        identity_raw["enabled"] = enabled_value.strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    for key, environment in (
        ("review_hour", "DSH_IDENTITY_REVIEW_HOUR"),
        ("review_minute", "DSH_IDENTITY_REVIEW_MINUTE"),
        ("poll_seconds", "DSH_IDENTITY_POLL_SECONDS"),
        ("window_days", "DSH_IDENTITY_WINDOW_DAYS"),
        ("cooccurrence_seconds", "DSH_IDENTITY_COOCCURRENCE_SECONDS"),
        ("arrival_seconds", "DSH_IDENTITY_ARRIVAL_SECONDS"),
        ("departure_seconds", "DSH_IDENTITY_DEPARTURE_SECONDS"),
        ("bind_threshold", "DSH_IDENTITY_BIND_THRESHOLD"),
        ("reject_threshold", "DSH_IDENTITY_REJECT_THRESHOLD"),
        ("support_reviews", "DSH_IDENTITY_SUPPORT_REVIEWS"),
        ("reject_reviews", "DSH_IDENTITY_REJECT_REVIEWS"),
        ("probability_smoothing", "DSH_IDENTITY_PROBABILITY_SMOOTHING"),
        ("max_pairs", "DSH_IDENTITY_MAX_PAIRS"),
        ("request_timeout_seconds", "DSH_IDENTITY_REQUEST_TIMEOUT_SECONDS"),
    ):
        _set_if_present(
            identity_raw,
            key,
            _env_value(
                environment,
                dotenv,
                default=identity_raw.get(key),
            ),
        )

    turn_raw = raw.setdefault("turn_detection", {})
    _set_if_present(
        turn_raw,
        "service_url",
        _env_value(
            "DSH_TURN_SERVICE_URL",
            dotenv,
            default=turn_raw.get("service_url"),
        ),
    )
    for key in ("python_executable", "service_script"):
        resolved = _path(
            _env_value(
                f"DSH_TURN_{key.upper()}",
                dotenv,
                default=turn_raw.get(key),
            ),
            base_dir=base_dir,
            resolve_symlinks=key != "python_executable",
        )
        if resolved is not None:
            turn_raw[key] = resolved
    profile_database = _path(
        _env_value(
            "DSH_TURN_PROFILE_DATABASE_PATH",
            dotenv,
            default=turn_raw.get(
                "profile_database_path",
                data_dir / "speech" / "profile.sqlite",
            ),
        ),
        base_dir=base_dir,
    )
    assert profile_database is not None
    turn_raw["profile_database_path"] = profile_database
    for key, environment in (
        ("enabled", "DSH_TURN_DETECTION_ENABLED"),
        ("autostart", "DSH_TURN_AUTOSTART"),
        ("personalization_enabled", "DSH_TURN_PERSONALIZATION_ENABLED"),
    ):
        value = _env_value(environment, dotenv)
        if value is not None:
            turn_raw[key] = value.strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }
    for key, environment in (
        ("complete_threshold", "DSH_TURN_COMPLETE_THRESHOLD"),
        ("probe_after_ms", "DSH_TURN_PROBE_AFTER_MS"),
        ("complete_after_silence_ms", "DSH_TURN_COMPLETE_AFTER_SILENCE_MS"),
        ("check_interval_ms", "DSH_TURN_CHECK_INTERVAL_MS"),
        ("max_wait_ms", "DSH_TURN_MAX_WAIT_MS"),
        ("fallback_silence_ms", "DSH_TURN_FALLBACK_SILENCE_MS"),
        ("continuation_window_seconds", "DSH_TURN_CONTINUATION_WINDOW_SECONDS"),
    ):
        _set_if_present(
            turn_raw,
            key,
            _env_value(
                environment,
                dotenv,
                default=turn_raw.get(key),
            ),
        )

    brain_raw = raw.setdefault("agent_brain", {})
    brain_dir = _path(
        _env_value(
            "DSH_AGENT_BRAIN_DIR",
            dotenv,
            default=brain_raw.get("data_dir", data_dir / "agent-brain"),
        ),
        base_dir=base_dir,
    )
    assert brain_dir is not None
    brain_raw["data_dir"] = brain_dir
    for key, environment in (("evolution_enabled", "DSH_AGENT_EVOLUTION_ENABLED"),):
        value = _env_value(environment, dotenv)
        if value is not None:
            brain_raw[key] = value.strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }
    for key, environment in (
        ("evolution_idle_minutes", "DSH_AGENT_EVOLUTION_IDLE_MINUTES"),
        ("evolution_min_turns", "DSH_AGENT_EVOLUTION_MIN_TURNS"),
        ("evolution_poll_seconds", "DSH_AGENT_EVOLUTION_POLL_SECONDS"),
        ("deep_dream_hour", "DSH_AGENT_DEEP_DREAM_HOUR"),
        ("deep_dream_minute", "DSH_AGENT_DEEP_DREAM_MINUTE"),
        ("embedding_service_url", "DSH_AGENT_EMBEDDING_SERVICE_URL"),
        ("embedding_model", "DSH_AGENT_EMBEDDING_MODEL"),
        ("request_timeout_seconds", "DSH_AGENT_REQUEST_TIMEOUT_SECONDS"),
        ("max_review_chars", "DSH_AGENT_MAX_REVIEW_CHARS"),
    ):
        _set_if_present(
            brain_raw,
            key,
            _env_value(
                environment,
                dotenv,
                default=brain_raw.get(key),
            ),
        )

    audio_raw = raw.setdefault("audio", {})
    _set_if_present(
        audio_raw,
        "input_name",
        _env_value(
            "DSH_VOICE_AUDIO_DEVICE",
            dotenv,
            default=audio_raw.get("input_name"),
        ),
    )
    _set_if_present(
        audio_raw,
        "output_name",
        _env_value(
            "DSH_VOICE_OUTPUT_DEVICE",
            dotenv,
            default=audio_raw.get("output_name"),
        ),
    )
    _set_if_present(
        audio_raw,
        "capture_mode",
        _env_value(
            "DSH_VOICE_CAPTURE_MODE",
            dotenv,
            default=audio_raw.get("capture_mode"),
        ),
    )
    _set_if_present(
        deepseek_raw,
        "tts_voice",
        _env_value(
            "DSH_VOICE_VOICE",
            dotenv,
            default=deepseek_raw.get("tts_voice"),
        ),
    )

    raw["dsh"] = {
        **dsh_raw,
        "home": dsh_home,
        "bin": dsh_bin,
        "node_dir": node_dir,
        "workspace": workspace,
        "patches": patches,
        "memory_file": memory_file,
    }
    raw["storage"] = {**storage_raw, "data_dir": data_dir}
    raw["doubao_tts"] = doubao_raw
    raw["speech_input"] = speech_raw
    raw["identity_fusion"] = identity_raw
    raw["turn_detection"] = turn_raw
    raw["agent_brain"] = brain_raw

    try:
        config = AppConfig.model_validate(raw)
    except Exception as exc:
        raise ConfigurationError(
            f"Invalid configuration in {source_path}: {exc}"
        ) from exc
    config.ensure_directories()
    return config
