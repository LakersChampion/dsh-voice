"""Write voice observations into the identity-fusion SQLite contract."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path


class IdentityVoiceEventStore:
    """Small SQLite writer owned by the voice gateway.

    The DSH identity-fusion plugin owns review and binding. This adapter only
    appends voice-profile observations; it never stores audio or embeddings.
    """

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS voice_profiles (
                profile_id TEXT PRIMARY KEY,
                display_name TEXT,
                first_seen_ms INTEGER NOT NULL,
                last_seen_ms INTEGER NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS voice_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                at_ms INTEGER NOT NULL,
                session_id TEXT,
                confidence REAL,
                metadata_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS voice_events_time
                ON voice_events (at_ms, profile_id);
            """
        )
        self._db.commit()
        self._lock = threading.RLock()

    def record_observation(
        self,
        speaker_id: str,
        *,
        session_id: str | None = None,
        confidence: float | None = None,
        at_ms: int | None = None,
    ) -> int:
        now = int(time.time() * 1000) if at_ms is None else int(at_ms)
        with self._lock:
            self._db.execute(
                """
                INSERT INTO voice_profiles
                    (profile_id, first_seen_ms, last_seen_ms)
                VALUES (?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    last_seen_ms = MAX(voice_profiles.last_seen_ms, excluded.last_seen_ms)
                """,
                (speaker_id, now, now),
            )
            cursor = self._db.execute(
                """
                INSERT INTO voice_events
                    (profile_id, event_type, at_ms, session_id, confidence)
                VALUES (?, 'observed', ?, ?, ?)
                """,
                (speaker_id, now, session_id, confidence),
            )
            self._db.commit()
            return int(cursor.lastrowid)

    def close(self) -> None:
        with self._lock:
            self._db.close()
