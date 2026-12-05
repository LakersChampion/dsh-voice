"""Local speaker embeddings with adaptive temporary retention."""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class SpeakerMatch:
    profile_id: str
    similarity: float
    is_new: bool
    observations: int
    distinct_days: int
    retention_days: int
    expires_at_ms: int


class SpeakerProfileStore:
    """Store speaker centroids, observations, and frequency-based expiry."""

    def __init__(
        self,
        path: Path,
        *,
        initial_ttl_days: int = 3,
        threshold: float = 0.6,
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.initial_ttl_days = max(1, int(initial_ttl_days))
        self.threshold = min(0.99, max(0.0, float(threshold)))
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS speaker_profiles (
                profile_id TEXT PRIMARY KEY,
                display_name TEXT,
                embedding BLOB NOT NULL,
                embedding_dim INTEGER NOT NULL,
                observations INTEGER NOT NULL,
                distinct_days INTEGER NOT NULL,
                first_seen_ms INTEGER NOT NULL,
                last_seen_ms INTEGER NOT NULL,
                retention_days INTEGER NOT NULL,
                expires_at_ms INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS speaker_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL,
                at_ms INTEGER NOT NULL,
                day_key TEXT NOT NULL,
                similarity REAL NOT NULL,
                FOREIGN KEY(profile_id) REFERENCES speaker_profiles(profile_id)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS speaker_observations_profile_day
                ON speaker_observations (profile_id, day_key);
            """
        )
        self._db.commit()

    def identify_or_create(
        self,
        embedding: np.ndarray,
        *,
        now_ms: int | None = None,
    ) -> SpeakerMatch:
        vector = _normalize(embedding)
        now = int(time.time() * 1000) if now_ms is None else int(now_ms)
        day_key = _local_day(now)
        with self._lock:
            self._delete_expired(now)
            best_id: str | None = None
            best_similarity = -1.0
            for row in self._db.execute(
                """
                SELECT profile_id, embedding
                FROM speaker_profiles
                WHERE expires_at_ms > ?
                """,
                (now,),
            ):
                candidate = _decode(row[1])
                similarity = float(np.dot(vector, candidate))
                if similarity > best_similarity:
                    best_id = str(row[0])
                    best_similarity = similarity
            if best_id is not None and best_similarity >= self.threshold:
                return self._observe_existing(best_id, vector, best_similarity, now, day_key)
            return self._create(vector, now, day_key)

    def cleanup_expired(self, now_ms: int | None = None) -> int:
        now = int(time.time() * 1000) if now_ms is None else int(now_ms)
        with self._lock:
            return self._delete_expired(now)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _create(self, vector: np.ndarray, now: int, day_key: str) -> SpeakerMatch:
        profile_id = f"spk-{uuid.uuid4().hex[:12]}"
        retention_days = self.initial_ttl_days
        expires = now + retention_days * 86_400_000
        self._db.execute(
            """
            INSERT INTO speaker_profiles
                (profile_id, embedding, embedding_dim, observations,
                 distinct_days, first_seen_ms, last_seen_ms,
                 retention_days, expires_at_ms)
            VALUES (?, ?, ?, 1, 1, ?, ?, ?, ?)
            """,
            (
                profile_id,
                vector.astype("<f4").tobytes(),
                len(vector),
                now,
                now,
                retention_days,
                expires,
            ),
        )
        self._insert_observation(profile_id, now, day_key, 1.0)
        self._db.commit()
        return SpeakerMatch(
            profile_id=profile_id,
            similarity=1.0,
            is_new=True,
            observations=1,
            distinct_days=1,
            retention_days=retention_days,
            expires_at_ms=expires,
        )

    def _observe_existing(
        self,
        profile_id: str,
        vector: np.ndarray,
        similarity: float,
        now: int,
        day_key: str,
    ) -> SpeakerMatch:
        row = self._db.execute(
            """
            SELECT embedding, observations, distinct_days, expires_at_ms
            FROM speaker_profiles WHERE profile_id = ?
            """,
            (profile_id,),
        ).fetchone()
        if row is None:
            return self._create(vector, now, day_key)
        old = _decode(row[0])
        observations = int(row[1]) + 1
        distinct_days = int(row[2])
        existing_day = self._db.execute(
            """
            SELECT 1 FROM speaker_observations
            WHERE profile_id = ? AND day_key = ? LIMIT 1
            """,
            (profile_id, day_key),
        ).fetchone()
        if existing_day is None:
            distinct_days += 1
        weight = min(int(row[1]), 20)
        centroid = _normalize((old * weight + vector) / (weight + 1))
        retention_days = _retention_days(
            observations,
            distinct_days,
            self.initial_ttl_days,
        )
        expires = max(
            int(row[3]),
            now + retention_days * 86_400_000,
        )
        self._db.execute(
            """
            UPDATE speaker_profiles
            SET embedding = ?, embedding_dim = ?, observations = ?,
                distinct_days = ?, last_seen_ms = ?,
                retention_days = ?, expires_at_ms = ?
            WHERE profile_id = ?
            """,
            (
                centroid.astype("<f4").tobytes(),
                len(centroid),
                observations,
                distinct_days,
                now,
                retention_days,
                expires,
                profile_id,
            ),
        )
        self._insert_observation(profile_id, now, day_key, similarity)
        self._db.commit()
        return SpeakerMatch(
            profile_id=profile_id,
            similarity=similarity,
            is_new=False,
            observations=observations,
            distinct_days=distinct_days,
            retention_days=retention_days,
            expires_at_ms=expires,
        )

    def _insert_observation(
        self,
        profile_id: str,
        now: int,
        day_key: str,
        similarity: float,
    ) -> None:
        self._db.execute(
            """
            INSERT INTO speaker_observations
                (profile_id, at_ms, day_key, similarity)
            VALUES (?, ?, ?, ?)
            """,
            (profile_id, now, day_key, float(similarity)),
        )

    def _delete_expired(self, now: int) -> int:
        cursor = self._db.execute(
            "DELETE FROM speaker_profiles WHERE expires_at_ms <= ?",
            (now,),
        )
        self._db.commit()
        return int(cursor.rowcount)


def _retention_days(observations: int, distinct_days: int, initial: int) -> int:
    if observations >= 20 or distinct_days >= 7:
        return max(initial, 180)
    if observations >= 10 or distinct_days >= 4:
        return max(initial, 90)
    if observations >= 5 or distinct_days >= 3:
        return max(initial, 30)
    if observations >= 2 or distinct_days >= 2:
        return max(initial, 7)
    return initial


def _normalize(vector: np.ndarray) -> np.ndarray:
    value = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(value))
    if value.size == 0 or not np.isfinite(norm) or norm <= 0:
        raise ValueError("speaker embedding must be a non-empty finite vector")
    return value / norm


def _decode(value: bytes) -> np.ndarray:
    return np.frombuffer(value, dtype="<f4").astype(np.float32)


def _local_day(now_ms: int) -> str:
    return datetime.fromtimestamp(now_ms / 1000).astimezone().date().isoformat()
