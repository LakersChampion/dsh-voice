from __future__ import annotations

from types import SimpleNamespace

from dsh_voice import cli
from dsh_voice.errors import DshRuntimeError


def test_run_loop_retries_expected_turn_errors(monkeypatch) -> None:
    calls = 0
    sleeps: list[int] = []
    closed = False

    class FakeAssistant:
        def run_once(self):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise DshRuntimeError("transient DSH failure")
            raise KeyboardInterrupt

        def close(self):
            nonlocal closed
            closed = True

    monkeypatch.setattr(cli, "load_config", lambda _path: SimpleNamespace())
    monkeypatch.setattr(cli, "_configure_logging", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli, "VoiceAssistant", lambda _config: FakeAssistant())
    monkeypatch.setattr(cli.time, "sleep", sleeps.append)

    result = cli.main(["run"])

    assert result == 130
    assert calls == 2
    assert sleeps == [3]
    assert closed
