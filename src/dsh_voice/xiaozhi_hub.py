"""Xiaozhi ESP32 device registry, OTA/6-digit pairing, reverse-MCP client, and camera vision."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import secrets
import sqlite3
import struct
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as default_email_policy
from pathlib import Path
from typing import Any

import httpx

from .xiaozhi_emotions import emotion_packet, normalize_xiaozhi_emotion

logger = logging.getLogger("dsh-xiaozhi-hub")

MCP_VERSION_MODERN = "2026-07-28"
MCP_VERSION_LEGACY = "2024-11-05"
CLIENT_INFO = {"name": "dsh-voice", "version": "0.2.0"}


def normalize_device_id(raw_device_id: str | None, *, fallback_client_id: str | None = None) -> str:
    """Turn a MAC address or custom ID into a clean, stable Xiaozhi device identifier."""

    candidate = (raw_device_id or "").strip()
    if not candidate and fallback_client_id:
        candidate = f"xiaozhi-{fallback_client_id.strip()[:12]}"
    if not candidate:
        return "xiaozhi-unknown"
    # Keep MAC addresses canonical lowercase colon-separated or clean slug.
    mac_hex = re.sub(r"[^0-9a-fA-F]", "", candidate)
    if len(mac_hex) == 12 and re.fullmatch(r"[0-9a-fA-F]{12}", mac_hex):
        pairs = [mac_hex[i : i + 2].lower() for i in range(0, 12, 2)]
        return ":".join(pairs)
    cleaned = re.sub(r"[^0-9A-Za-z._:-]+", "-", candidate).strip("-")
    return cleaned[:96] or "xiaozhi-unknown"


def identity_fusion_device_id(device_id: str) -> str:
    """Stable prefixed ID stored in identity-fusion SQLite (`xiaozhi-aa11bb22cc33`)."""

    slug = re.sub(r"[^0-9A-Za-z._-]+", "", device_id.lower())
    if slug.startswith("xiaozhi"):
        return f"xiaozhi-{slug.removeprefix('xiaozhi').lstrip('-_')}"
    return f"xiaozhi-{slug or 'unknown'}"


class IdentityDeviceEventWriter:
    """Write Xiaozhi ESP32 connect/disconnect/seen telemetry into identity-fusion SQLite."""

    def __init__(self, database_path: Path | None) -> None:
        self._path = database_path
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        if database_path is not None:
            database_path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(database_path, check_same_thread=False)
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA busy_timeout = 5000")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS devices (
                    device_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'mobile',
                    label TEXT,
                    mac TEXT,
                    ip TEXT,
                    fingerprint TEXT,
                    first_seen_ms INTEGER NOT NULL,
                    last_seen_ms INTEGER NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS device_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    at_ms INTEGER NOT NULL,
                    source TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS device_events_time
                    ON device_events (at_ms, device_id);
                """
            )
            db.commit()
            self._db = db

    def record(
        self,
        *,
        device_id: str,
        event_type: str,
        label: str | None = None,
        mac: str | None = None,
        ip: str | None = None,
        fingerprint: str | None = None,
        metadata: dict[str, Any] | None = None,
        at_ms: int | None = None,
    ) -> None:
        if self._db is None:
            return
        now = int(time.time() * 1000) if at_ms is None else int(at_ms)
        fusion_id = identity_fusion_device_id(device_id)
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._lock:
            self._db.execute(
                """
                INSERT INTO devices
                    (device_id, kind, label, mac, ip, fingerprint,
                     first_seen_ms, last_seen_ms, metadata_json)
                VALUES (?, 'other', ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    label = COALESCE(excluded.label, devices.label),
                    mac = COALESCE(excluded.mac, devices.mac),
                    ip = COALESCE(excluded.ip, devices.ip),
                    fingerprint = COALESCE(excluded.fingerprint, devices.fingerprint),
                    last_seen_ms = MAX(devices.last_seen_ms, excluded.last_seen_ms),
                    metadata_json = excluded.metadata_json
                """,
                (fusion_id, label, mac, ip, fingerprint, now, now, meta_json),
            )
            self._db.execute(
                """
                INSERT INTO device_events
                    (device_id, event_type, at_ms, source, metadata_json)
                VALUES (?, ?, ?, 'xiaozhi-gateway', ?)
                """,
                (fusion_id, event_type, now, meta_json),
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None


class XiaozhiDeviceStore:
    """Durable SQLite catalog of Xiaozhi ESP32 terminals, pairing codes, and MCP tools."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS xiaozhi_devices (
                row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL UNIQUE,
                client_id TEXT,
                mac TEXT,
                label TEXT,
                room TEXT,
                board_type TEXT,
                chip_model TEXT,
                firmware_version TEXT,
                ip TEXT,
                ssid TEXT,
                rssi INTEGER,
                approved INTEGER NOT NULL DEFAULT 0,
                activation_code TEXT,
                activation_challenge TEXT,
                mcp_version TEXT,
                features_json TEXT NOT NULL DEFAULT '{}',
                display_json TEXT NOT NULL DEFAULT '{}',
                tools_json TEXT NOT NULL DEFAULT '[]',
                last_emotion TEXT NOT NULL DEFAULT 'neutral',
                last_speaker_id TEXT,
                first_seen_ms INTEGER NOT NULL,
                last_seen_ms INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_xiaozhi_activation_code
                ON xiaozhi_devices (activation_code);
            """
        )
        self._db.commit()

    def upsert_from_ota(
        self,
        *,
        device_id: str,
        client_id: str | None,
        user_agent: str | None,
        payload: dict[str, Any],
        remote_ip: str | None,
        auto_approve: bool,
    ) -> dict[str, Any]:
        now = int(time.time() * 1000)
        board = payload.get("board") if isinstance(payload.get("board"), dict) else {}
        app_info = (
            payload.get("application") if isinstance(payload.get("application"), dict) else {}
        )
        display = payload.get("display") if isinstance(payload.get("display"), dict) else {}
        proto = payload.get("protocol") if isinstance(payload.get("protocol"), dict) else {}
        features = proto.get("features") if isinstance(proto.get("features"), dict) else {}

        ua_board, ua_ver = _split_user_agent(user_agent)
        board_type = str(board.get("type") or board.get("name") or ua_board or "").strip() or None
        firmware_version = str(app_info.get("version") or ua_ver or "").strip() or None
        chip_model = str(payload.get("chip_model_name") or "").strip() or None
        mac = str(payload.get("mac_address") or board.get("mac") or "").strip() or (
            device_id if ":" in device_id else None
        )
        ip = str(board.get("ip") or remote_ip or "").strip() or None
        ssid = str(board.get("ssid") or "").strip() or None
        rssi_raw = board.get("rssi")
        rssi = int(rssi_raw) if isinstance(rssi_raw, (int, float)) else None

        with self._lock:
            existing = self._db.execute(
                "SELECT * FROM xiaozhi_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if existing is None:
                approved = 1 if auto_approve else 0
                code = None if approved else self._generate_unique_code_locked()
                challenge = None if approved else str(uuid.uuid4())
                default_label = board_type or f"小智终端 {device_id[-5:]}"
                self._db.execute(
                    """
                    INSERT INTO xiaozhi_devices (
                        device_id, client_id, mac, label, board_type, chip_model,
                        firmware_version, ip, ssid, rssi, approved, activation_code,
                        activation_challenge, features_json, display_json,
                        first_seen_ms, last_seen_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        device_id,
                        client_id,
                        mac,
                        default_label,
                        board_type,
                        chip_model,
                        firmware_version,
                        ip,
                        ssid,
                        rssi,
                        approved,
                        code,
                        challenge,
                        json.dumps(features, ensure_ascii=False),
                        json.dumps(display, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
            else:
                approved = 1 if (existing["approved"] or auto_approve) else 0
                code = None if approved else (
                    existing["activation_code"] or self._generate_unique_code_locked()
                )
                challenge = None if approved else (
                    existing["activation_challenge"] or str(uuid.uuid4())
                )
                self._db.execute(
                    """
                    UPDATE xiaozhi_devices SET
                        client_id = COALESCE(?, client_id),
                        mac = COALESCE(?, mac),
                        board_type = COALESCE(?, board_type),
                        chip_model = COALESCE(?, chip_model),
                        firmware_version = COALESCE(?, firmware_version),
                        ip = COALESCE(?, ip),
                        ssid = COALESCE(?, ssid),
                        rssi = COALESCE(?, rssi),
                        approved = ?,
                        activation_code = ?,
                        activation_challenge = ?,
                        features_json = CASE WHEN ? != '{}' THEN ? ELSE features_json END,
                        display_json = CASE WHEN ? != '{}' THEN ? ELSE display_json END,
                        last_seen_ms = ?
                    WHERE device_id = ?
                    """,
                    (
                        client_id,
                        mac,
                        board_type,
                        chip_model,
                        firmware_version,
                        ip,
                        ssid,
                        rssi,
                        approved,
                        code,
                        challenge,
                        json.dumps(features, ensure_ascii=False),
                        json.dumps(features, ensure_ascii=False),
                        json.dumps(display, ensure_ascii=False),
                        json.dumps(display, ensure_ascii=False),
                        now,
                        device_id,
                    ),
                )
            self._db.commit()
            row = self._db.execute(
                "SELECT * FROM xiaozhi_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            assert row is not None
            return _row_to_dict(row)

    def touch_connection(
        self,
        *,
        device_id: str,
        client_id: str | None = None,
        remote_ip: str | None = None,
        features: dict[str, Any] | None = None,
        auto_approve: bool = True,
    ) -> dict[str, Any]:
        now = int(time.time() * 1000)
        mac = device_id if ":" in device_id else None
        with self._lock:
            existing = self._db.execute(
                "SELECT * FROM xiaozhi_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if existing is None:
                approved = 1 if auto_approve else 0
                code = None if approved else self._generate_unique_code_locked()
                challenge = None if approved else str(uuid.uuid4())
                self._db.execute(
                    """
                    INSERT INTO xiaozhi_devices (
                        device_id, client_id, mac, label, ip, approved,
                        activation_code, activation_challenge, features_json,
                        first_seen_ms, last_seen_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        device_id,
                        client_id,
                        mac,
                        f"小智终端 {device_id[-5:]}",
                        remote_ip,
                        approved,
                        code,
                        challenge,
                        json.dumps(features or {}, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
            else:
                approved = 1 if (existing["approved"] or auto_approve) else 0
                feat_json = json.dumps(features, ensure_ascii=False) if features else None
                self._db.execute(
                    """
                    UPDATE xiaozhi_devices SET
                        client_id = COALESCE(?, client_id),
                        ip = COALESCE(?, ip),
                        approved = ?,
                        features_json = COALESCE(?, features_json),
                        last_seen_ms = ?
                    WHERE device_id = ?
                    """,
                    (client_id, remote_ip, approved, feat_json, now, device_id),
                )
            self._db.commit()
            row = self._db.execute(
                "SELECT * FROM xiaozhi_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            assert row is not None
            return _row_to_dict(row)

    def update_tools(
        self,
        device_id: str,
        *,
        mcp_version: str | None,
        tools: list[dict[str, Any]],
    ) -> None:
        with self._lock:
            self._db.execute(
                """
                UPDATE xiaozhi_devices
                SET mcp_version = COALESCE(?, mcp_version),
                    tools_json = ?,
                    last_seen_ms = ?
                WHERE device_id = ?
                """,
                (
                    mcp_version,
                    json.dumps(tools, ensure_ascii=False),
                    int(time.time() * 1000),
                    device_id,
                ),
            )
            self._db.commit()

    def update_turn_context(
        self,
        device_id: str,
        *,
        emotion: str | None = None,
        speaker_id: str | None = None,
    ) -> None:
        with self._lock:
            self._db.execute(
                """
                UPDATE xiaozhi_devices
                SET last_emotion = COALESCE(?, last_emotion),
                    last_speaker_id = COALESCE(?, last_speaker_id),
                    last_seen_ms = ?
                WHERE device_id = ?
                """,
                (
                    normalize_xiaozhi_emotion(emotion) if emotion else None,
                    speaker_id,
                    int(time.time() * 1000),
                    device_id,
                ),
            )
            self._db.commit()

    def approve(
        self,
        identifier: str,
        *,
        label: str | None = None,
        room: str | None = None,
    ) -> dict[str, Any] | None:
        key = identifier.strip()
        if not key:
            return None
        normalized_id = normalize_device_id(key)
        with self._lock:
            row = self._db.execute(
                """
                SELECT * FROM xiaozhi_devices
                WHERE activation_code = ? OR device_id = ? OR device_id = ?
                ORDER BY last_seen_ms DESC LIMIT 1
                """,
                (key, key, normalized_id),
            ).fetchone()
            if row is None:
                return None
            self._db.execute(
                """
                UPDATE xiaozhi_devices
                SET approved = 1,
                    activation_code = NULL,
                    activation_challenge = NULL,
                    label = COALESCE(?, label),
                    room = COALESCE(?, room),
                    last_seen_ms = ?
                WHERE device_id = ?
                """,
                (
                    label.strip() if label and label.strip() else None,
                    room.strip() if room and room.strip() else None,
                    int(time.time() * 1000),
                    row["device_id"],
                ),
            )
            self._db.commit()
            updated = self._db.execute(
                "SELECT * FROM xiaozhi_devices WHERE device_id = ?",
                (row["device_id"],),
            ).fetchone()
            return _row_to_dict(updated) if updated is not None else None

    def get(self, device_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM xiaozhi_devices WHERE device_id = ? OR label = ? OR room = ?",
                (device_id, device_id, device_id),
            ).fetchone()
            if row is None:
                norm = normalize_device_id(device_id)
                row = self._db.execute(
                    "SELECT * FROM xiaozhi_devices WHERE device_id = ?",
                    (norm,),
                ).fetchone()
            return _row_to_dict(row) if row is not None else None

    def list_all(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM xiaozhi_devices ORDER BY last_seen_ms DESC"
            ).fetchall()
            return [_row_to_dict(row) for row in rows]

    def _generate_unique_code_locked(self) -> str:
        for _ in range(20):
            code = f"{secrets.randbelow(900_000) + 100_000:06d}"
            clash = self._db.execute(
                "SELECT 1 FROM xiaozhi_devices WHERE activation_code = ?",
                (code,),
            ).fetchone()
            if clash is None:
                return code
        return f"{secrets.randbelow(900_000) + 100_000:06d}"

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _split_user_agent(user_agent: str | None) -> tuple[str | None, str | None]:
    if not user_agent or "/" not in user_agent:
        return (user_agent.strip() if user_agent else None), None
    left, right = user_agent.strip().split("/", 1)
    return left.strip() or None, right.strip() or None


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "row_id": int(row["row_id"]),
        "device_id": str(row["device_id"]),
        "client_id": row["client_id"],
        "mac": row["mac"],
        "label": row["label"],
        "room": row["room"],
        "board_type": row["board_type"],
        "chip_model": row["chip_model"],
        "firmware_version": row["firmware_version"],
        "ip": row["ip"],
        "ssid": row["ssid"],
        "rssi": row["rssi"],
        "approved": bool(row["approved"]),
        "activation_code": row["activation_code"],
        "activation_challenge": row["activation_challenge"],
        "mcp_version": row["mcp_version"],
        "features": _loads_or(row["features_json"], {}),
        "display": _loads_or(row["display_json"], {}),
        "tools": _loads_or(row["tools_json"], []),
        "last_emotion": row["last_emotion"] or "neutral",
        "last_speaker_id": row["last_speaker_id"],
        "first_seen_ms": int(row["first_seen_ms"]),
        "last_seen_ms": int(row["last_seen_ms"]),
    }


def _loads_or(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except ValueError:
        return fallback


@dataclass
class XiaozhiLiveSession:
    """Represents one active Xiaozhi WebSocket connection and its reverse-MCP state."""

    device_id: str
    session_id: str
    client_id: str | None
    protocol_version: int
    send_json: Callable[[dict[str, Any]], Awaitable[None]]
    send_audio_pcm: Callable[[bytes, int, str | None], Awaitable[None]]
    abort_current_speech: Callable[[str], None]
    remote_ip: str | None = None
    connected_at_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    state: str = "idle"
    listen_mode: str = "auto"
    audio_format: str = "opus"
    uplink_sample_rate: int = 16_000
    downlink_sample_rate: int = 24_000
    frame_duration_ms: int = 60
    features: dict[str, Any] = field(default_factory=dict)
    mcp_version: str | None = None
    mcp_ready: bool = False
    tools: list[dict[str, Any]] = field(default_factory=list)
    vision_supported: bool = False
    _rpc_counter: int = 10_000
    _pending_rpc: dict[int | str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    _send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send_packet(self, message: dict[str, Any]) -> None:
        async with self._send_lock:
            await self.send_json(message)

    def next_rpc_id(self) -> int:
        self._rpc_counter += 1
        return self._rpc_counter

    def resolve_mcp_message(self, payload: dict[str, Any]) -> bool:
        rpc_id = payload.get("id")
        if rpc_id is None:
            return False
        fut = self._pending_rpc.pop(rpc_id, None)
        if fut is None and isinstance(rpc_id, str) and rpc_id.isdigit():
            fut = self._pending_rpc.pop(int(rpc_id), None)
        elif fut is None and isinstance(rpc_id, int):
            fut = self._pending_rpc.pop(str(rpc_id), None)
        if fut is not None and not fut.done():
            fut.set_result(payload)
            return True
        return False

    async def rpc_request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        rpc_id: int | str | None = None,
        timeout: float = 8.0,
    ) -> dict[str, Any]:
        req_id = self.next_rpc_id() if rpc_id is None else rpc_id
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_rpc[req_id] = future
        rpc_payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            rpc_payload["params"] = params
        envelope = {
            "session_id": self.session_id,
            "type": "mcp",
            "payload": rpc_payload,
        }
        try:
            await self.send_packet(envelope)
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending_rpc.pop(req_id, None)

    def fail_all_pending(self, reason: str) -> None:
        for fut in list(self._pending_rpc.values()):
            if not fut.done():
                fut.set_exception(RuntimeError(reason))
        self._pending_rpc.clear()


def _modern_meta(
    *,
    vision_config: dict[str, str] | None = None,
) -> dict[str, Any]:
    capabilities: dict[str, Any] = {}
    if vision_config:
        capabilities["extensions"] = {"me.xiaozhi/vision": vision_config}
    return {
        "io.modelcontextprotocol/protocolVersion": MCP_VERSION_MODERN,
        "io.modelcontextprotocol/clientInfo": dict(CLIENT_INFO),
        "io.modelcontextprotocol/clientCapabilities": capabilities,
    }


class XiaozhiHub:
    """Coordinates live Xiaozhi sessions, OTA bootstrap, MCP warmup/calls, and vision."""

    def __init__(
        self,
        *,
        data_dir: Path,
        identity_db_path: Path | None = None,
        pairing_mode: str = "auto",
        public_ws_url: str = "",
        public_http_url: str = "",
        device_token: str = "",
        vision_explainer: VisionExplainer | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.xiaozhi_dir = data_dir / "xiaozhi"
        self.captures_dir = self.xiaozhi_dir / "captures"
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        self.store = XiaozhiDeviceStore(self.xiaozhi_dir / "devices.sqlite")
        self.identity_writer = IdentityDeviceEventWriter(identity_db_path)
        self.pairing_mode = pairing_mode if pairing_mode in {"auto", "code"} else "auto"
        self.public_ws_url = public_ws_url.strip()
        self.public_http_url = public_http_url.strip().rstrip("/")
        self.device_token = device_token.strip()
        self.vision = vision_explainer or VisionExplainer.from_environment(
            captures_dir=self.captures_dir
        )
        self._sessions: dict[str, XiaozhiLiveSession] = {}
        self._lock = threading.RLock()

    @property
    def auto_approve(self) -> bool:
        return self.pairing_mode == "auto"

    def resolve_ws_url(self, host_header: str | None, scheme: str = "http") -> str:
        if self.public_ws_url:
            return self.public_ws_url
        host = (host_header or "127.0.0.1:8780").strip()
        ws_scheme = "wss" if scheme in {"https", "wss"} else "ws"
        return f"{ws_scheme}://{host}/xiaozhi/v1/"

    def resolve_vision_url(self, host_header: str | None, scheme: str = "http") -> str:
        if self.public_http_url:
            return f"{self.public_http_url}/xiaozhi/vision/explain"
        host = (host_header or "127.0.0.1:8780").strip()
        http_scheme = "https" if scheme in {"https", "wss"} else "http"
        return f"{http_scheme}://{host}/xiaozhi/vision/explain"

    def handle_ota(
        self,
        *,
        device_id: str | None,
        client_id: str | None,
        user_agent: str | None,
        payload: dict[str, Any],
        host_header: str | None,
        scheme: str,
        remote_ip: str | None,
    ) -> dict[str, Any]:
        norm_id = normalize_device_id(device_id, fallback_client_id=client_id)
        record = self.store.upsert_from_ota(
            device_id=norm_id,
            client_id=client_id,
            user_agent=user_agent,
            payload=payload,
            remote_ip=remote_ip,
            auto_approve=self.auto_approve,
        )
        self.identity_writer.record(
            device_id=norm_id,
            event_type="seen",
            label=record.get("label"),
            mac=record.get("mac"),
            ip=record.get("ip"),
            fingerprint=record.get("board_type"),
            metadata={
                "protocol": "xiaozhi-ota",
                "firmware_version": record.get("firmware_version"),
                "ssid": record.get("ssid"),
                "rssi": record.get("rssi"),
            },
        )

        now_dt = datetime.now().astimezone()
        utc_offset = now_dt.utcoffset()
        tz_minutes = int(utc_offset.total_seconds() // 60) if utc_offset else 480
        ws_url = self.resolve_ws_url(host_header, scheme)
        running_fw = record.get("firmware_version") or "2.5.4"

        # Note per upstream ota_zh.md: omit `mqtt` entirely so firmware selects WebSocket!
        response: dict[str, Any] = {
            "websocket": {
                "url": ws_url,
                "token": self.device_token,
                "version": 1,
            },
            "server_time": {
                "timestamp": int(time.time() * 1000),
                "timezone_offset": tz_minutes,
            },
            "firmware": {
                "version": running_fw,
                "url": "",
            },
        }
        if not record["approved"] and record.get("activation_code"):
            code = record["activation_code"]
            response["activation"] = {
                "code": code,
                "message": f"DSH Voice 配对码\n{code}",
                "challenge": record.get("activation_challenge") or str(uuid.uuid4()),
                "timeout_ms": 30000,
            }
        return response

    def check_activation(
        self,
        *,
        device_id: str | None,
        client_id: str | None,
    ) -> tuple[int, dict[str, Any]]:
        norm_id = normalize_device_id(device_id, fallback_client_id=client_id)
        record = self.store.get(norm_id)
        if record is None:
            record = self.store.touch_connection(
                device_id=norm_id,
                client_id=client_id,
                auto_approve=self.auto_approve,
            )
        if record["approved"]:
            return 200, {
                "message": "Device activated",
                "device_id": record["row_id"],
            }
        return 202, {
            "message": "Waiting for approval in DSH Voice",
            "code": record.get("activation_code"),
        }

    def register_live_session(self, session: XiaozhiLiveSession) -> dict[str, Any]:
        with self._lock:
            previous = self._sessions.get(session.device_id)
            if previous is not None and previous is not session:
                previous.fail_all_pending("Replaced by newer WebSocket connection")
            self._sessions[session.device_id] = session
        record = self.store.touch_connection(
            device_id=session.device_id,
            client_id=session.client_id,
            remote_ip=session.remote_ip,
            features=session.features,
            auto_approve=self.auto_approve,
        )
        # Preload previously cached tools until live MCP warmup finishes.
        if record.get("tools") and not session.tools:
            session.tools = list(record["tools"])
        self.identity_writer.record(
            device_id=session.device_id,
            event_type="connected",
            label=record.get("label"),
            mac=record.get("mac"),
            ip=session.remote_ip or record.get("ip"),
            fingerprint=record.get("board_type"),
            metadata={
                "session_id": session.session_id,
                "audio_format": session.audio_format,
                "protocol_version": session.protocol_version,
            },
        )
        return record

    def unregister_live_session(self, session: XiaozhiLiveSession) -> None:
        session.fail_all_pending("WebSocket disconnected")
        removed = False
        with self._lock:
            if self._sessions.get(session.device_id) is session:
                self._sessions.pop(session.device_id, None)
                removed = True
        if removed:
            record = self.store.get(session.device_id) or {}
            self.identity_writer.record(
                device_id=session.device_id,
                event_type="disconnected",
                label=record.get("label"),
                mac=record.get("mac"),
                ip=session.remote_ip or record.get("ip"),
                fingerprint=record.get("board_type"),
                metadata={"session_id": session.session_id},
            )

    def get_live_session(self, identifier: str | None = None) -> XiaozhiLiveSession | None:
        with self._lock:
            if not self._sessions:
                return None
            if not identifier or identifier == "default" or identifier == "auto":
                return next(reversed(self._sessions.values()))
            if identifier in self._sessions:
                return self._sessions[identifier]
            norm = normalize_device_id(identifier)
            if norm in self._sessions:
                return self._sessions[norm]
        record = self.store.get(identifier)
        if record is not None:
            with self._lock:
                return self._sessions.get(record["device_id"])
        return None

    async def warmup_mcp(
        self,
        session: XiaozhiLiveSession,
        *,
        vision_url: str,
    ) -> list[dict[str, Any]]:
        """Run dual-version Xiaozhi MCP discovery (`2026-07-28` -> `2024-11-05` fallback)."""

        if session.features.get("mcp") is False:
            return []
        try:
            selected_version: str | None = None
            if session.features.get("mcp_20260728") is True:
                selected_version = MCP_VERSION_MODERN
            else:
                discover_resp = await session.rpc_request(
                    "server/discover",
                    {"_meta": _modern_meta()},
                    rpc_id=10000,
                    timeout=3.5,
                )
                if "result" in discover_resp and isinstance(discover_resp["result"], dict):
                    res = discover_resp["result"]
                    supported = res.get("supportedVersions") or []
                    caps = res.get("capabilities") or {}
                    exts = caps.get("extensions") if isinstance(caps, dict) else {}
                    if isinstance(exts, dict) and "me.xiaozhi/vision" in exts:
                        session.vision_supported = True
                    if not supported or MCP_VERSION_MODERN in supported:
                        selected_version = MCP_VERSION_MODERN
                    elif MCP_VERSION_LEGACY in supported:
                        selected_version = MCP_VERSION_LEGACY
                elif "error" in discover_resp:
                    err = discover_resp.get("error") or {}
                    if err.get("code") == -32601:
                        selected_version = MCP_VERSION_LEGACY

            if selected_version == MCP_VERSION_LEGACY:
                init_resp = await session.rpc_request(
                    "initialize",
                    {
                        "protocolVersion": MCP_VERSION_LEGACY,
                        "capabilities": {
                            "vision": {
                                "url": vision_url,
                                "token": self.device_token,
                            }
                        },
                        "clientInfo": dict(CLIENT_INFO),
                    },
                    timeout=4.0,
                )
                if "error" in init_resp:
                    logger.warning(
                        "Legacy MCP initialize failed on %s: %s",
                        session.device_id,
                        init_resp["error"],
                    )
                    return []
                await session.send_packet(
                    {
                        "session_id": session.session_id,
                        "type": "mcp",
                        "payload": {
                            "jsonrpc": "2.0",
                            "method": "notifications/initialized",
                        },
                    }
                )
            elif selected_version is None:
                return []

            tools = await self._fetch_all_mcp_tools(session, selected_version)
            session.mcp_version = selected_version
            session.tools = tools
            session.mcp_ready = True
            if any(t.get("name") == "self.camera.take_photo" for t in tools):
                session.vision_supported = True
            self.store.update_tools(
                session.device_id,
                mcp_version=selected_version,
                tools=tools,
            )
            logger.info(
                "MCP warmup complete for %s (version=%s, tools=%d)",
                session.device_id,
                selected_version,
                len(tools),
            )
            return tools
        except TimeoutError:
            logger.debug("MCP warmup timed out on %s (device may have no MCP tools)", session.device_id)
            return []
        except Exception as exc:  # noqa: BLE001
            logger.warning("MCP warmup failed on %s: %s", session.device_id, exc)
            return []

    async def _fetch_all_mcp_tools(
        self,
        session: XiaozhiLiveSession,
        protocol_version: str,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        cursor: str | None = None
        for page in range(16):
            if protocol_version == MCP_VERSION_MODERN:
                params: dict[str, Any] = {
                    "withUserTools": True,
                    "_meta": _modern_meta(),
                }
                if cursor:
                    params["cursor"] = cursor
                resp = await session.rpc_request(
                    "tools/list",
                    params,
                    rpc_id=f"list-{page + 1}",
                    timeout=4.0,
                )
            else:
                params = {"cursor": cursor} if cursor else {}
                resp = await session.rpc_request(
                    "tools/list",
                    params,
                    timeout=4.0,
                )
            result = resp.get("result")
            if not isinstance(result, dict):
                break
            page_tools = result.get("tools")
            if isinstance(page_tools, list):
                for item in page_tools:
                    if isinstance(item, dict) and item.get("name"):
                        collected.append(item)
            next_cursor = result.get("nextCursor")
            if isinstance(next_cursor, str) and next_cursor.strip():
                cursor = next_cursor
            else:
                break
        return collected

    async def call_device_tool(
        self,
        identifier: str | None,
        *,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        vision_url: str,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        session = self.get_live_session(identifier)
        if session is None:
            raise LookupError(
                f"Xiaozhi device '{identifier or 'default'}' is not currently connected"
            )
        version = session.mcp_version or (
            MCP_VERSION_MODERN
            if session.features.get("mcp_20260728")
            else MCP_VERSION_LEGACY
        )
        args = dict(arguments or {})
        params: dict[str, Any] = {
            "name": tool_name,
            "arguments": args,
        }
        if version == MCP_VERSION_MODERN:
            needs_vision = tool_name == "self.camera.take_photo" or session.vision_supported
            vision_cfg = (
                {"url": vision_url, "token": self.device_token} if needs_vision else None
            )
            params["_meta"] = _modern_meta(vision_config=vision_cfg)

        response = await session.rpc_request(
            "tools/call",
            params,
            timeout=timeout,
        )
        if "error" in response:
            return {
                "ok": False,
                "device_id": session.device_id,
                "tool": tool_name,
                "error": response["error"],
            }
        result = response.get("result") if isinstance(response.get("result"), dict) else {}
        is_error = bool(result.get("isError"))
        content = result.get("content") if isinstance(result.get("content"), list) else []
        texts: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                texts.append(item["text"])
        return {
            "ok": not is_error,
            "device_id": session.device_id,
            "tool": tool_name,
            "is_error": is_error,
            "text": "\n".join(texts).strip(),
            "content": content,
        }

    async def push_notification(
        self,
        identifier: str | None,
        *,
        message: str = "",
        emotion: str | None = None,
        alert_status: str | None = None,
        pcm_24k: bytes | None = None,
    ) -> dict[str, Any]:
        session = self.get_live_session(identifier)
        if session is None:
            raise LookupError(
                f"Xiaozhi device '{identifier or 'default'}' is not currently connected"
            )
        emo = emotion_packet(emotion or "happy")
        await session.send_packet(emo.to_message(session.session_id))
        if alert_status:
            await session.send_packet(
                {
                    "session_id": session.session_id,
                    "type": "alert",
                    "status": alert_status[:32],
                    "message": message,
                    "emotion": emo.emotion,
                }
            )
        if pcm_24k:
            await session.send_audio_pcm(pcm_24k, 24_000, message or None)
        self.store.update_turn_context(session.device_id, emotion=emo.emotion)
        return {
            "ok": True,
            "device_id": session.device_id,
            "session_id": session.session_id,
            "emotion": emo.emotion,
            "alert_sent": bool(alert_status),
            "audio_sent": bool(pcm_24k),
        }

    def list_devices_view(self) -> dict[str, Any]:
        stored = self.store.list_all()
        with self._lock:
            live_map = dict(self._sessions)
        devices: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in stored:
            dev_id = item["device_id"]
            seen_ids.add(dev_id)
            live = live_map.get(dev_id)
            merged = dict(item)
            merged["online"] = live is not None
            merged["state"] = live.state if live is not None else "offline"
            merged["audio_format"] = live.audio_format if live is not None else None
            merged["connected_at_ms"] = live.connected_at_ms if live is not None else None
            if live is not None and live.tools:
                merged["tools"] = live.tools
            devices.append(merged)
        for dev_id, live in live_map.items():
            if dev_id not in seen_ids:
                devices.append(
                    {
                        "device_id": dev_id,
                        "label": f"小智终端 {dev_id[-5:]}",
                        "online": True,
                        "approved": True,
                        "state": live.state,
                        "audio_format": live.audio_format,
                        "mcp_version": live.mcp_version,
                        "tools": live.tools,
                        "connected_at_ms": live.connected_at_ms,
                    }
                )
        pending = [
            {
                "device_id": d["device_id"],
                "code": d.get("activation_code"),
                "board_type": d.get("board_type"),
                "ip": d.get("ip"),
                "last_seen_ms": d.get("last_seen_ms"),
            }
            for d in devices
            if not d.get("approved") and d.get("activation_code")
        ]
        return {
            "pairing_mode": self.pairing_mode,
            "online_count": sum(1 for d in devices if d.get("online")),
            "total_count": len(devices),
            "pending_activations": pending,
            "devices": devices,
        }

    def close(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.fail_all_pending("Gateway shutting down")
        self.vision.close()
        self.store.close()
        self.identity_writer.close()


@dataclass(frozen=True)
class ParsedVisionUpload:
    question: str
    image_bytes: bytes
    mime_type: str
    filename: str


def parse_multipart_vision(content_type: str, body: bytes) -> ParsedVisionUpload:
    """Parse Xiaozhi ESP32 camera multipart/form-data upload using stdlib email.parser."""

    if not content_type or "multipart/form-data" not in content_type.lower():
        raise ValueError("Content-Type must be multipart/form-data")
    if not body:
        raise ValueError("Empty multipart request body")
    raw_message = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
        + body
    )
    msg = BytesParser(policy=default_email_policy).parsebytes(raw_message)
    if not msg.is_multipart():
        raise ValueError("Malformed multipart/form-data payload")

    question = ""
    image_bytes = b""
    mime_type = "image/jpeg"
    filename = "capture.jpg"

    for part in msg.iter_parts():
        disp_name = part.get_param("name", header="content-disposition")
        part_filename = part.get_filename()
        part_ctype = part.get_content_type()
        payload = part.get_payload(decode=True) or b""
        if disp_name == "question" and not part_filename:
            question = payload.decode("utf-8", errors="replace").strip()
        elif (
            part_filename
            or disp_name in {"file", "image", "photo"}
            or part_ctype.startswith("image/")
        ) and payload:
            image_bytes = payload
            if part_ctype.startswith("image/"):
                mime_type = part_ctype
            elif payload.startswith(b"\x89PNG\r\n\x1a\n"):
                mime_type = "image/png"
            else:
                mime_type = "image/jpeg"
            filename = part_filename or (
                "capture.png" if mime_type == "image/png" else "capture.jpg"
            )

    if not image_bytes:
        raise ValueError("Multipart upload contained no image bytes")
    return ParsedVisionUpload(
        question=question or "请用简洁自然的口语描述画面里有什么。",
        image_bytes=image_bytes,
        mime_type=mime_type,
        filename=filename,
    )


def inspect_image_dimensions(image_bytes: bytes) -> tuple[int, int] | None:
    """Extract (width, height) from PNG or JPEG headers without external image libraries."""

    if len(image_bytes) >= 24 and image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        width, height = struct.unpack(">II", image_bytes[16:24])
        return int(width), int(height)
    if len(image_bytes) >= 4 and image_bytes[:2] == b"\xff\xd8":
        idx = 2
        n = len(image_bytes)
        while idx + 4 <= n:
            if image_bytes[idx] != 0xFF:
                idx += 1
                continue
            marker = image_bytes[idx + 1]
            idx += 2
            if marker in {0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
                continue
            if idx + 2 > n:
                break
            seg_len = struct.unpack(">H", image_bytes[idx : idx + 2])[0]
            if seg_len < 2 or idx + seg_len > n:
                break
            if marker in {0xC0, 0xC1, 0xC2, 0xC3} and seg_len >= 7:
                height, width = struct.unpack(">HH", image_bytes[idx + 3 : idx + 7])
                return int(width), int(height)
            idx += seg_len
    return None


class VisionExplainer:
    """Multimodal VLM client for Xiaozhi `self.camera.take_photo` uploads."""

    def __init__(
        self,
        *,
        captures_dir: Path,
        api_base_url: str = "",
        api_key: str = "",
        model: str = "",
        timeout_seconds: float = 30.0,
    ) -> None:
        self.captures_dir = captures_dir
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        self.api_base_url = api_base_url.strip().rstrip("/")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self._client = httpx.Client(timeout=timeout_seconds)

    @classmethod
    def from_environment(cls, *, captures_dir: Path) -> VisionExplainer:
        import os

        from .config import load_dotenv

        dotenv = load_dotenv(Path.cwd() / ".env")

        def env(key: str, default: str = "") -> str:
            return os.environ.get(key, dotenv.get(key, default)).strip()

        return cls(
            captures_dir=captures_dir,
            api_base_url=env("DSH_VISION_BASE_URL", ""),
            api_key=env("DSH_VISION_API_KEY", ""),
            model=env("DSH_VISION_MODEL", ""),
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_base_url and self.model)

    def explain(
        self,
        upload: ParsedVisionUpload,
        *,
        device_id: str,
    ) -> dict[str, Any]:
        ext = ".png" if upload.mime_type == "image/png" else ".jpg"
        digest = hashlib.sha256(upload.image_bytes).hexdigest()[:12]
        safe_dev = re.sub(r"[^0-9A-Za-z._-]+", "_", device_id)
        latest_path = self.captures_dir / f"latest-{safe_dev}{ext}"
        latest_path.write_bytes(upload.image_bytes)
        dims = inspect_image_dimensions(upload.image_bytes)

        if self.configured:
            answer = self._call_openai_vision(upload)
        else:
            dim_text = f"{dims[0]}x{dims[1]}" if dims else f"{len(upload.image_bytes)} 字节"
            answer = (
                f"已收到设备 {device_id} 拍摄的画面（{dim_text}，已保存到 {latest_path.name}）。"
                "当前尚未在 .env 配置视觉大模型（DSH_VISION_BASE_URL / DSH_VISION_API_KEY / DSH_VISION_MODEL），"
                "配置任意 OpenAI 兼容多模态模型（如 Qwen-VL、Doubao-Vision、GPT-4o 或本地 Ollama VLM）后即可实时识别画面细节。"
            )
        meta = {
            "device_id": device_id,
            "question": upload.question,
            "mime_type": upload.mime_type,
            "bytes": len(upload.image_bytes),
            "dimensions": list(dims) if dims else None,
            "sha256_prefix": digest,
            "saved_path": str(latest_path),
            "at_ms": int(time.time() * 1000),
            "response": answer,
        }
        (self.captures_dir / f"latest-{safe_dev}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return {
            "success": True,
            "action": "RESPONSE",
            "response": answer,
            "text": answer,
            "question": upload.question,
            "device_id": device_id,
            "dimensions": list(dims) if dims else None,
            "saved_file": latest_path.name,
        }

    def _call_openai_vision(self, upload: ParsedVisionUpload) -> str:
        b64 = base64.b64encode(upload.image_bytes).decode("ascii")
        data_uri = f"data:{upload.mime_type};base64,{b64}"
        endpoint = (
            self.api_base_url
            if self.api_base_url.endswith("/chat/completions")
            else f"{self.api_base_url}/chat/completions"
        )
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        resp = self._client.post(
            endpoint,
            headers=headers,
            json={
                "model": self.model,
                "messages": [
                    {
                        "role": "system",
                        "content": "你是小智语音硬件的视觉眼睛，请用简洁自然的中文口语直接回答用户关于摄像头画面的问题。",
                    },
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": upload.question},
                            {"type": "image_url", "image_url": {"url": data_uri}},
                        ],
                    },
                ],
                "max_tokens": 350,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()
        raise RuntimeError("Vision API returned an empty completion")

    def close(self) -> None:
        self._client.close()
