"""Pipecat semantic end-of-turn client and per-user timing adaptation."""

from __future__ import annotations

import base64
import logging
import os
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from .config import TurnDetectionConfig

logger = logging.getLogger(__name__)

_CONTINUATION_MARKERS = (
    "还没说完",
    "没说完",
    "等一下",
    "等等",
    "我是说",
    "我刚才说",
    "继续",
    "然后呢",
    "不是这个意思",
    "我说的是",
)


@dataclass(frozen=True)
class TurnPrediction:
    complete: bool
    probability: float
    model: str


class SpeechProfileStore:
    """Persist a small, explainable model of one user's pause behavior."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS endpoint_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ended_at REAL NOT NULL,
                probability REAL NOT NULL,
                silence_ms INTEGER NOT NULL,
                corrected INTEGER NOT NULL DEFAULT 0,
                transcript TEXT
            )
            """
        )
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                threshold REAL NOT NULL,
                max_wait_ms INTEGER NOT NULL,
                corrections INTEGER NOT NULL DEFAULT 0,
                observations INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL
            )
            """
        )
        self._db.commit()

    def threshold(self, fallback: float) -> float:
        with self._lock:
            row = self._db.execute(
                "SELECT threshold FROM profile WHERE id = 1"
            ).fetchone()
            return max(fallback, float(row[0])) if row else fallback

    def max_wait_ms(self, fallback: int) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT max_wait_ms FROM profile WHERE id = 1"
            ).fetchone()
            return max(fallback, int(row[0])) if row else fallback

    def record_endpoint(
        self,
        probability: float,
        silence_ms: int,
        *,
        now: float | None = None,
    ) -> int:
        with self._lock:
            ended_at = time.time() if now is None else now
            cursor = self._db.execute(
                """
                INSERT INTO endpoint_events
                    (ended_at, probability, silence_ms)
                VALUES (?, ?, ?)
                """,
                (ended_at, probability, silence_ms),
            )
            self._ensure_profile(ended_at)
            self._db.execute(
                """
                UPDATE profile
                SET observations = observations + 1, updated_at = ?
                WHERE id = 1
                """,
                (ended_at,),
            )
            self._db.commit()
            return int(cursor.lastrowid)

    def observe_next_transcript(
        self,
        transcript: str,
        *,
        fallback_threshold: float,
        fallback_wait_ms: int,
        continuation_window_seconds: float,
        now: float | None = None,
    ) -> bool:
        with self._lock:
            normalized = "".join(transcript.strip().split())
            if not normalized or not _looks_like_continuation(normalized):
                return False
            current = time.time() if now is None else now
            row = self._db.execute(
                """
                SELECT id, ended_at
                FROM endpoint_events
                WHERE corrected = 0
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()
            if row is None or current - float(row[1]) > continuation_window_seconds:
                return False
            self._ensure_profile(current)
            self._db.execute(
                "UPDATE endpoint_events SET corrected = 1, transcript = ? WHERE id = ?",
                (normalized[:1000], int(row[0])),
            )
            self._db.execute(
                """
                UPDATE profile
                SET threshold = MIN(0.90, threshold + 0.04),
                    max_wait_ms = MIN(6000, max_wait_ms + 300),
                    corrections = corrections + 1,
                    updated_at = ?
                WHERE id = 1
                """,
                (current,),
            )
            threshold = self.threshold(fallback_threshold)
            wait_ms = self.max_wait_ms(fallback_wait_ms)
            logger.info(
                "Speech profile learned a premature endpoint: threshold=%.2f wait=%dms",
                threshold,
                wait_ms,
            )
            self._db.commit()
            return True

    def snapshot(
        self,
        *,
        fallback_threshold: float,
        fallback_wait_ms: int,
    ) -> dict[str, Any]:
        with self._lock:
            row = self._db.execute(
                """
                SELECT threshold, max_wait_ms, corrections, observations, updated_at
                FROM profile WHERE id = 1
                """
            ).fetchone()
            if row is None:
                return {
                    "threshold": fallback_threshold,
                    "max_wait_ms": fallback_wait_ms,
                    "corrections": 0,
                    "observations": 0,
                    "updated_at": None,
                }
            return {
                "threshold": max(fallback_threshold, float(row[0])),
                "max_wait_ms": max(fallback_wait_ms, int(row[1])),
                "corrections": int(row[2]),
                "observations": int(row[3]),
                "updated_at": float(row[4]),
            }

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _ensure_profile(self, now: float) -> None:
        with self._lock:
            self._db.execute(
                """
                INSERT OR IGNORE INTO profile
                    (id, threshold, max_wait_ms, corrections, observations, updated_at)
                VALUES (1, 0.55, 3500, 0, 0, ?)
                """,
                (now,),
            )


class PipecatTurnDetector:
    """Call a local Pipecat Smart Turn sidecar and manage its lifecycle."""

    def __init__(self, config: TurnDetectionConfig):
        self.config = config
        self.profile = SpeechProfileStore(config.profile_database_path)
        self._client = httpx.Client(
            timeout=httpx.Timeout(config.request_timeout_seconds, connect=1.0),
            follow_redirects=False,
        )
        self._process: subprocess.Popen[bytes] | None = None
        self._log_handle: Any | None = None
        self._service_lock = threading.RLock()
        self._check_lock = threading.Lock()
        self._last_check_at = 0.0

    def predict(self, samples: np.ndarray, sample_rate: int) -> TurnPrediction | None:
        if not self.config.enabled:
            return None
        if not self._ensure_service():
            return None
        pcm = np.asarray(samples, dtype="<i2").reshape(-1).tobytes()
        try:
            response = self._client.post(
                f"{self.config.service_url}/turn",
                json={
                    "pcm_b64": base64.b64encode(pcm).decode("ascii"),
                    "sample_rate": sample_rate,
                },
            )
            if response.status_code != 200:
                logger.warning(
                    "Pipecat smart turn failed with HTTP %d: %s",
                    response.status_code,
                    response.text[:300],
                )
                return None
            payload = response.json()
            return TurnPrediction(
                complete=bool(payload.get("complete")),
                probability=float(payload.get("probability", 0)),
                model=str(payload.get("model", "pipecat-smart-turn-v3.2")),
            )
        except (httpx.HTTPError, TypeError, ValueError) as exc:
            logger.warning("Pipecat smart turn request failed: %s", exc)
            return None

    def ensure_service(self) -> bool:
        """Start or connect the sidecar before another plugin needs embeddings."""

        if not self.config.enabled:
            return False
        return self._ensure_service()

    def should_probe(self) -> bool:
        with self._check_lock:
            now = time.monotonic()
            if now - self._last_check_at < self.config.check_interval_ms / 1000:
                return False
            self._last_check_at = now
            return True

    def threshold(self) -> float:
        if not self.config.personalization_enabled:
            return self.config.complete_threshold
        return self.profile.threshold(self.config.complete_threshold)

    def max_wait_ms(self) -> int:
        if not self.config.personalization_enabled:
            return self.config.max_wait_ms
        return self.profile.max_wait_ms(self.config.max_wait_ms)

    def record_endpoint(self, prediction: TurnPrediction, silence_ms: int) -> None:
        if self.config.personalization_enabled:
            self.profile.record_endpoint(prediction.probability, silence_ms)

    def observe_next_transcript(self, transcript: str) -> bool:
        if not self.config.personalization_enabled:
            return False
        return self.profile.observe_next_transcript(
            transcript,
            fallback_threshold=self.config.complete_threshold,
            fallback_wait_ms=self.config.max_wait_ms,
            continuation_window_seconds=self.config.continuation_window_seconds,
        )

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "service_url": self.config.service_url,
            "service_ready": self._is_healthy(),
            **self.profile.snapshot(
                fallback_threshold=self.config.complete_threshold,
                fallback_wait_ms=self.config.max_wait_ms,
            ),
        }

    def close(self) -> None:
        self.profile.close()
        self._client.close()
        with self._service_lock:
            process = self._process
            self._process = None
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
            if self._log_handle is not None:
                self._log_handle.close()
                self._log_handle = None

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
                    "Pipecat service is unavailable and autostart paths are invalid"
                )
                return False
            log_path = Path("data/logs/pipecat-service.log").resolve()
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
                "--embedding-model",
                "BAAI/bge-small-zh-v1.5",
            ]
            self._process = subprocess.Popen(
                command,
                cwd=script.parent.parent,
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            return self._wait_for_health()

    def _wait_for_health(self) -> bool:
        for _ in range(80):
            if self._is_healthy():
                return True
            if self._process is not None and self._process.poll() is not None:
                logger.warning(
                    "Pipecat service exited with code %s",
                    self._process.returncode,
                )
                return False
            time.sleep(0.25)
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


def _looks_like_continuation(text: str) -> bool:
    return any(marker in text for marker in _CONTINUATION_MARKERS)


def _url_port(url: str) -> int:
    parsed = httpx.URL(url)
    return parsed.port or 8765
