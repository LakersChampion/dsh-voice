from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dsh_voice.config import load_config
from dsh_voice.dsh_bridge import DshAgentBridge
from dsh_voice.errors import DshRuntimeError


class FakeHandle:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.prompts: list[str] = []

    def run(self, prompt: str, *, time_zone: str):
        assert time_zone == "Asia/Shanghai"
        self.prompts.append(prompt)

        class Result:
            final_response = f"answer:{prompt}"

        return Result()


class FakeHarness:
    def __init__(self):
        self.started = False
        self.started_sessions: list[str] = []
        self.resumed_sessions: list[str] = []
        self.closed = False

    def start(self):
        self.started = True

    def start_session(self, session_id: str):
        self.started_sessions.append(session_id)
        return FakeHandle(session_id)

    def resume_session(self, session_id: str):
        self.resumed_sessions.append(session_id)
        return FakeHandle(session_id)

    def close(self):
        self.closed = True


def _config(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        f"""
[deepseek]
api_key = "key"
model = "model"

[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[identity]
user_id = "user-a"
device_id = "device-a"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    return load_config(path)


def test_first_run_creates_and_second_run_resumes(tmp_path: Path) -> None:
    harness = FakeHarness()
    config = _config(tmp_path)
    bridge = DshAgentBridge(
        config,
        harness_factory=lambda _config: harness,
    )
    assert bridge.ask("one") == "answer:one"
    bridge.close()
    assert harness.started
    assert len(harness.started_sessions) == 1
    assert harness.closed

    second_harness = FakeHarness()
    second = DshAgentBridge(
        config,
        harness_factory=lambda _config: second_harness,
    )
    assert second.ask("two") == "answer:two"
    second.close()
    assert second_harness.resumed_sessions == harness.started_sessions


def test_same_process_reuses_handle(tmp_path: Path) -> None:
    harness = FakeHarness()
    config = _config(tmp_path)
    bridge = DshAgentBridge(config, harness_factory=lambda _config: harness)
    bridge.ask("one")
    bridge.ask("two")
    assert len(harness.started_sessions) == 1
    bridge.close()


def test_speaker_id_uses_an_isolated_harness_and_session(tmp_path: Path) -> None:
    first = FakeHarness()
    second = FakeHarness()
    harnesses = iter([first, second])
    bridge = DshAgentBridge(
        _config(tmp_path),
        harness_factory=lambda _config: next(harnesses),
    )

    assert bridge.ask_for_speaker("hello", "spk-a") == "answer:hello"
    assert bridge.ask_for_speaker("world", "spk-b") == "answer:world"
    assert first.started
    assert second.started
    assert first.started_sessions
    assert second.started_sessions
    bridge.close()


def test_failed_turn_resets_runtime_and_resumes_session(tmp_path: Path) -> None:
    class FailingHandle:
        def run(self, prompt: str, *, time_zone: str):
            raise RuntimeError("runtime disconnected")

    class FailingHarness(FakeHarness):
        def start_session(self, session_id: str):
            self.started_sessions.append(session_id)
            return FailingHandle()

    first = FailingHarness()
    second = FakeHarness()
    harnesses = iter([first, second])
    bridge = DshAgentBridge(
        _config(tmp_path),
        harness_factory=lambda _config: next(harnesses),
    )

    with pytest.raises(DshRuntimeError, match="DSH turn failed"):
        bridge.ask("one")

    assert first.closed
    assert bridge.ask("two") == "answer:two"
    assert second.resumed_sessions == first.started_sessions
    bridge.close()


def test_empty_assistant_response_resets_runtime(tmp_path: Path) -> None:
    class EmptyHandle:
        def run(self, prompt: str, *, time_zone: str):
            return SimpleNamespace(final_response="")

    class EmptyHarness(FakeHarness):
        def start_session(self, session_id: str):
            self.started_sessions.append(session_id)
            return EmptyHandle()

    harness = EmptyHarness()
    bridge = DshAgentBridge(
        _config(tmp_path),
        harness_factory=lambda _config: harness,
    )

    with pytest.raises(DshRuntimeError, match="without assistant text"):
        bridge.ask("one")

    assert harness.closed
    bridge.close()


def test_cloud_preflight_runs_before_harness_start(monkeypatch, tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
api_key = "key"
model = "model"

[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[identity]
user_id = "user-a"
device_id = "device-a"

[memory_cloud]
url = "https://memory.example.com"
token = "token"
namespace = "user-a"
device_id = "device-a"
preflight_sync = true

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    calls = []

    def fake_run(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout='{"revision":1}\n', stderr="")

    monkeypatch.setattr("dsh_voice.dsh_bridge.subprocess.run", fake_run)
    harness = FakeHarness()
    bridge = DshAgentBridge(
        load_config(config_path),
        harness_factory=lambda _config: harness,
    )
    bridge.start()
    bridge.close()

    assert harness.started
    assert len(calls) == 1
    command = calls[0][0][0]
    assert any("sync.js" in item for item in command)
    assert "--apply" in command
