from __future__ import annotations

from pathlib import Path

from dsh_voice.config import load_config


def test_load_config_applies_environment(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[deepseek]
base_url = "https://example.invalid"
chat_base_url = "https://chat.example.invalid/anthropic"
model = "chat"

[dsh]
home = "state/dsh"
bin = "bin/dsh.cmd"
patches = ["patch-one.yml", "patch-two.yml"]
memory_file = "state/memory.jsonl"

[identity]
user_id = "from-file"
device_id = "device"

[storage]
data_dir = "state"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")
    monkeypatch.setenv("DSH_VOICE_USER_ID", "from-env")
    monkeypatch.setenv("DSH_VOICE_AUDIO_DEVICE", "Bluetooth")

    config = load_config(config_path)

    assert config.deepseek.api_key == "secret"
    assert config.deepseek.base_url == "https://example.invalid"
    assert config.deepseek.chat_base_url == "https://chat.example.invalid/anthropic"
    assert config.identity.user_id == "from-env"
    assert config.audio.input_name == "Bluetooth"
    assert config.storage.data_dir == (tmp_path / "state").resolve()
    assert config.dsh.home == (tmp_path / "state" / "dsh").resolve()
    assert config.dsh.patches == [
        (tmp_path / "patch-one.yml").resolve(),
        (tmp_path / "patch-two.yml").resolve(),
    ]
    assert config.dsh.memory_file == (tmp_path / "state" / "memory.jsonl").resolve()
    assert config.sessions_path.is_absolute()


def _write_config(tmp_path: Path) -> Path:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[dsh]
home = "state/dsh"

[storage]
data_dir = "state"
""",
        encoding="utf-8",
    )
    return config_path


def test_config_file_wins_over_ambient_dsh_home(monkeypatch, tmp_path: Path) -> None:
    """DSH_HOME belongs to the harness; it must not hijack the gateway home."""

    monkeypatch.delenv("DSH_VOICE_HOME", raising=False)
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "harness-home"))

    config = load_config(_write_config(tmp_path))

    assert config.dsh.home == (tmp_path / "state" / "dsh").resolve()


def test_dsh_voice_home_overrides_config_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "harness-home"))
    monkeypatch.setenv("DSH_VOICE_HOME", str(tmp_path / "voice-home"))

    config = load_config(_write_config(tmp_path))

    assert config.dsh.home == (tmp_path / "voice-home").resolve()


def test_dsh_home_is_the_last_resort(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DSH_VOICE_HOME", raising=False)
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "harness-home"))
    config_path = tmp_path / "config.toml"
    config_path.write_text('[storage]\ndata_dir = "state"\n', encoding="utf-8")

    config = load_config(config_path)

    assert config.dsh.home == (tmp_path / "harness-home").resolve()


def test_load_config_uses_environment_when_toml_omits_values(
    monkeypatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[dsh]
home = "dsh"

[identity]
user_id = "user"
device_id = "device"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv(
        "DEEPSEEK_CHAT_BASE_URL",
        "https://chat.example.invalid/anthropic/",
    )
    monkeypatch.setenv("DEEPSEEK_MODEL", "custom-model")

    config = load_config(config_path)

    assert config.deepseek.base_url == "https://example.invalid/v1"
    assert config.deepseek.chat_base_url == "https://chat.example.invalid/anthropic"
    assert config.deepseek.model == "custom-model"


def test_presence_environment_normalizes_mac_and_command(
    monkeypatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[dsh]
home = "dsh"

[identity]
user_id = "user"
device_id = "device"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("DSH_PHONE_MAC", "aa-bb-cc-dd-ee-ff")
    monkeypatch.setenv("DSH_PHONE_IP", "192.168.1.10")
    monkeypatch.setenv("DSH_PRESENCE_PROVIDER", "command")
    monkeypatch.setenv("DSH_PRESENCE_COMMAND", '["router-probe", "--phone"]')
    monkeypatch.setenv("DSH_PRESENCE_GRACE_SECONDS", "120")

    config = load_config(config_path)

    assert config.presence.phone_mac == "AA:BB:CC:DD:EE:FF"
    assert config.presence.phone_ip == "192.168.1.10"
    assert config.presence.provider == "command"
    assert config.presence.command == ["router-probe", "--phone"]
    assert config.presence.absence_grace_seconds == 120


def test_memory_cloud_environment(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[dsh]
home = "dsh"

[identity]
user_id = "user"
device_id = "device"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("DSH_MEMORY_CLOUD_URL", "https://memory.example.com")
    monkeypatch.setenv("DSH_MEMORY_CLOUD_TOKEN", "device-token")
    monkeypatch.setenv("DSH_MEMORY_CLOUD_NAMESPACE", "shared-user")
    monkeypatch.setenv("DSH_MEMORY_SYNC_IDLE_MINUTES", "7")
    monkeypatch.setenv("DSH_MEMORY_SYNC_STATE_DB", "state/sync.sqlite")

    config = load_config(config_path)

    assert config.memory_cloud.enabled is True
    assert config.memory_cloud.url == "https://memory.example.com"
    assert config.memory_cloud.namespace == "shared-user"
    assert config.memory_cloud.idle_minutes == 7
    assert (
        config.memory_cloud.state_database_path
        == (tmp_path / "state" / "sync.sqlite").resolve()
    )


def test_doubao_tts_environment(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[dsh]
home = "dsh"

[identity]
user_id = "user"
device_id = "device"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("DOUBAO_TTS_ENABLED", "true")
    monkeypatch.setenv("DOUBAO_API_KEY", "speech-key")
    monkeypatch.setenv("DOUBAO_VOICE", "zh_female_xiaohe_uranus_bigtts")
    monkeypatch.setenv("DOUBAO_SPEECH_RATE", "10")

    config = load_config(config_path)

    assert config.doubao_tts.usable is True
    assert config.doubao_tts.api_key == "speech-key"
    assert config.doubao_tts.voice == "zh_female_xiaohe_uranus_bigtts"
    assert config.doubao_tts.speech_rate == 10
