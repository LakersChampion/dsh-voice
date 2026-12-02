"""Stable user-to-DSH Session mapping."""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .errors import DshRuntimeError


@dataclass(frozen=True)
class SessionRecord:
    """One durable DSH Session associated with a user."""

    user_id: str
    session_id: str
    created_at: int
    updated_at: int
    devices: tuple[str, ...]


class SessionStore:
    """Atomically persist one DSH Session id per user."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._records = self._load()

    def _load(self) -> dict[str, SessionRecord]:
        if not self.path.is_file():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DshRuntimeError(
                f"Cannot read session map {self.path}: {exc}"
            ) from exc
        if payload.get("version") != 1 or not isinstance(payload.get("sessions"), dict):
            raise DshRuntimeError(f"Unsupported session map format: {self.path}")
        records: dict[str, SessionRecord] = {}
        for user_id, raw in payload["sessions"].items():
            try:
                records[user_id] = SessionRecord(
                    user_id=str(raw["user_id"]),
                    session_id=str(raw["session_id"]),
                    created_at=int(raw["created_at"]),
                    updated_at=int(raw["updated_at"]),
                    devices=tuple(str(item) for item in raw.get("devices", [])),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise DshRuntimeError(
                    f"Invalid session record for {user_id!r}: {exc}"
                ) from exc
        return records

    def get(self, user_id: str) -> SessionRecord | None:
        with self._lock:
            return self._records.get(user_id)

    def put(self, record: SessionRecord) -> None:
        with self._lock:
            self._records[record.user_id] = record
            self._save()

    def record_device(self, user_id: str, device_id: str) -> SessionRecord | None:
        with self._lock:
            record = self._records.get(user_id)
            if record is None or device_id in record.devices:
                return record
            updated = SessionRecord(
                user_id=record.user_id,
                session_id=record.session_id,
                created_at=record.created_at,
                updated_at=_now_ms(),
                devices=(*record.devices, device_id),
            )
            self._records[user_id] = updated
            self._save()
            return updated

    def _save(self) -> None:
        payload = {
            "version": 1,
            "sessions": {
                user_id: {
                    **asdict(record),
                    "devices": list(record.devices),
                }
                for user_id, record in sorted(self._records.items())
            },
        }
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, self.path)
        except OSError as exc:
            raise DshRuntimeError(
                f"Cannot save session map {self.path}: {exc}"
            ) from exc


def _now_ms() -> int:
    return int(time.time() * 1000)
