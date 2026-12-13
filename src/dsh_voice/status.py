"""Publish the live audio-pipeline state for the read-only console.

The console is a separate process and cannot open PortAudio safely, so the
gateway is the only component that knows whether the microphone really opened.
It writes a tiny JSON document that the console reads; failures here must never
affect a conversation.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

_WRITE_INTERVAL_SECONDS = 0.3
_HEARTBEAT_SECONDS = 5.0


class StatusWriter:
    """Atomically publish one small JSON document, throttled and fail-safe."""

    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.RLock()
        self._last_write = 0.0
        self._stop = threading.Event()
        self._data: dict[str, Any] = {
            "pid": os.getpid(),
            "startedMs": _now_ms(),
            "state": "starting",
            "updatedMs": _now_ms(),
        }
        self.flush()
        self._heartbeat = threading.Thread(
            target=self._beat,
            name="dsh-voice-status-heartbeat",
            daemon=True,
        )
        self._heartbeat.start()

    def close(self) -> None:
        self._stop.set()

    def _beat(self) -> None:
        """Keep the heartbeat fresh while the process waits for speech."""

        while not self._stop.wait(_HEARTBEAT_SECONDS):
            with self._lock:
                self._data["updatedMs"] = _now_ms()
                self._last_write = time.monotonic()
            self.flush()

    @property
    def path(self) -> Path:
        return self._path

    def update(self, *, force: bool = False, **fields: Any) -> None:
        # A state transition must be visible immediately: the console polls this
        # file, and the next write may be minutes away while we wait for speech.
        force = force or "state" in fields or "error" in fields
        now = time.monotonic()
        with self._lock:
            self._data.update(fields)
            self._data["updatedMs"] = _now_ms()
            if not force and now - self._last_write < _WRITE_INTERVAL_SECONDS:
                return
            self._last_write = now
        self.flush()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def flush(self) -> None:
        with self._lock:
            payload = dict(self._data)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._path.with_suffix(self._path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            os.replace(temporary, self._path)
        except OSError:
            # Status reporting is diagnostic only; a locked or full disk must not
            # interrupt listening.
            pass


def describe_device(device: object) -> dict[str, Any] | None:
    """Shrink a resolved endpoint into the fields the console shows."""

    if device is None:
        return None
    name = getattr(device, "name", None)
    index = getattr(device, "index", None)
    rate = getattr(device, "sample_rate", None)
    if name is None and index is None:
        return None
    return {
        "name": str(name).splitlines()[0] if name else None,
        "index": index,
        "sampleRate": rate,
    }


def _now_ms() -> int:
    return int(time.time() * 1000)
