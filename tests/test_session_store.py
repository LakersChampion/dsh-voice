from __future__ import annotations

from pathlib import Path

from dsh_voice.session_store import SessionRecord, SessionStore


def test_session_store_records_devices_and_reloads(tmp_path: Path) -> None:
    path = tmp_path / "sessions.json"
    store = SessionStore(path)
    record = SessionRecord(
        user_id="user-a",
        session_id="voice-a",
        created_at=1,
        updated_at=1,
        devices=("device-a",),
    )
    store.put(record)
    store.record_device("user-a", "device-b")

    reloaded = SessionStore(path)
    loaded = reloaded.get("user-a")
    assert loaded is not None
    assert loaded.session_id == "voice-a"
    assert loaded.devices == ("device-a", "device-b")
    assert path.read_text(encoding="utf-8").endswith("\n")
