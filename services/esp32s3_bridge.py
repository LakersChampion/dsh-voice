"""ESP32-S3 companion serial bridge: COM3 <-> DSH Xiaozhi gateway control plane.

Responsibilities:
1. Open the ESP32-S3 NDJSON serial channel (CH340 on COM3 @ 115200).
2. Register + heartbeat the board on the gateway so it appears in the console.
3. Expose a tiny local HTTP control plane:
   - GET  /health          -> bridge + serial status
   - POST /led             -> {"state": "thinking"} or {"rgb": "#RRGGBB"}
   - POST /lock            -> lock Windows + LED -> locked
   - GET  /events          -> recent button events
4. Map physical button events to real actions:
   - single  -> wake/barge-in feedback (LED listening) + recorded event
   - double  -> camera snapshot request + recorded event
   - long    -> lock Windows workstation + LED locked

Run: .venv/Scripts/python.exe services/esp32s3_bridge.py
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import queue
import sys
import threading
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlparse

import httpx
import serial
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("esp32s3-bridge")

DEFAULT_COM = "COM3"
BAUD = 115200
HEARTBEAT_SECONDS = 10.0


class LedCommand(BaseModel):
    state: str | None = None
    rgb: str | None = None
    brightness: int | None = None


class Esp32Bridge:
    def __init__(
        self,
        *,
        com_port: str = DEFAULT_COM,
        gateway_url: str = "http://127.0.0.1:8780",
        token: str = "",
    ) -> None:
        self.com_port = com_port
        self.gateway_url = gateway_url.rstrip("/")
        self.token = token.strip()
        self.device_id: str | None = None
        self.serial_lock = threading.Lock()
        self._ser: serial.Serial | None = None
        self._running = False
        self._events: deque[dict] = deque(maxlen=200)
        self._event_seq = 0
        self._tx_queue: queue.Queue[str] = queue.Queue()
        self._client = httpx.Client(timeout=3.0)

    # ---- serial -----------------------------------------------------------
    def _open_serial(self) -> serial.Serial | None:
        try:
            ser = serial.Serial(self.com_port, BAUD, timeout=0.1)
            ser.dtr = False
            ser.rts = False
            return ser
        except serial.SerialException as exc:
            logger.warning("Cannot open %s: %s", self.com_port, exc)
            return None

    def _send_json(self, payload: dict) -> None:
        line = json.dumps(payload, ensure_ascii=False)
        with self.serial_lock:
            if self._ser is not None and self._ser.is_open:
                try:
                    self._ser.write((line + "\n").encode("utf-8"))
                    return
                except serial.SerialException as exc:
                    logger.warning("Serial write failed: %s", exc)
        self._tx_queue.put(line)

    def send_led(self, *, state: str | None = None, rgb: str | None = None,
                 brightness: int | None = None) -> dict:
        payload: dict = {"type": "led"}
        if state:
            payload["state"] = state
        if rgb:
            payload["rgb"] = rgb
        if brightness is not None:
            self._send_json({"type": "brightness", "value": int(brightness)})
            return {"ok": True, "brightness": int(brightness)}
        self._send_json(payload)
        return {"ok": True, **payload}

    def _record_event(self, event: str, extra: dict | None = None) -> None:
        self._event_seq += 1
        item = {
            "seq": self._event_seq,
            "type": event,
            "at_ms": int(time.time() * 1000),
            **(extra or {}),
        }
        self._events.append(item)
        logger.info("BUTTON EVENT: %s", json.dumps(item, ensure_ascii=False))

    # ---- gateway registration --------------------------------------------
    def _gateway_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def register_on_gateway(self) -> None:
        if self.device_id is None:
            return
        try:
            resp = self._client.post(
                f"{self.gateway_url}/xiaozhi/ota/",
                headers={
                    **self._gateway_headers(),
                    "Device-Id": self.device_id,
                    "Client-Id": "esp32s3-bridge",
                    "User-Agent": "dsh-esp32s3-companion/0.1.0",
                },
                json={
                    "version": 2,
                    "mac_address": self.device_id.removeprefix("esp32s3-"),
                    "chip_model_name": "esp32s3-companion",
                    "application": {"name": "dsh-companion", "version": "0.1.0"},
                    "board": {
                        "type": "esp32s3-companion",
                        "name": "桌面小智按键灯",
                        "rssi": -30,
                    },
                    "protocol": {"features": {"mcp": False}},
                },
            )
            if resp.status_code == 200:
                logger.info("Registered %s on gateway (heartbeat)", self.device_id)
            else:
                logger.warning("Gateway heartbeat HTTP %d: %s", resp.status_code, resp.text[:160])
        except httpx.HTTPError as exc:
            logger.warning("Gateway heartbeat failed: %s", exc)

    # ---- main loops -------------------------------------------------------
    def _handle_line(self, raw: str) -> None:
        line = raw.strip()
        if not line:
            return
        # Bootloader may emit a stray byte right before our JSON (e.g. "?{...}").
        brace = line.find("{")
        if brace < 0:
            logger.debug("serial noise: %s", line[:120])
            return
        line = line[brace:]
        try:
            msg = json.loads(line)
        except ValueError:
            logger.debug("bad json: %s", line[:120])
            return
        mtype = msg.get("type")
        if mtype == "hello":
            self.device_id = str(msg.get("device") or "esp32s3-unknown")
            logger.info("ESP32-S3 online: %s", self.device_id)
            self.register_on_gateway()
            return
        if mtype == "pong":
            logger.debug("pong heap=%s", msg.get("heap"))
            return
        if mtype == "button":
            event = str(msg.get("event") or "")
            if event == "single":
                self._record_event("single", {"action": "wake"})
                self.send_led(state="listening")
                time.sleep(0.8)
                self.send_led(state="idle")
            elif event == "double":
                self._record_event("double", {"action": "camera"})
                self.send_led(state="alert")
                time.sleep(0.5)
                self.send_led(state="idle")
            elif event == "long":
                self._record_event("long", {"action": "lock"})
                self.lock_workstation()
            return
        if mtype == "ack":
            logger.debug("ack: %s", line)
            return

    def lock_workstation(self) -> dict:
        self.send_led(state="locked")
        try:
            ctypes.windll.user32.LockWorkStation()
            self._record_event("locked", {"action": "lock"})
            return {"ok": True, "locked": True}
        except Exception as exc:  # noqa: BLE001
            logger.warning("LockWorkStation failed: %s", exc)
            return {"ok": False, "locked": False, "error": str(exc)}

    def _reset_probe(self) -> None:
        """Pulse EN (via RTS) to reboot the ESP32-S3 so it re-emits its hello frame."""
        with self.serial_lock:
            if self._ser is None or not self._ser.is_open:
                return
            try:
                self._ser.rts = True
                time.sleep(0.15)
                self._ser.rts = False
                logger.info("Sent EN reset pulse to elicit hello")
            except serial.SerialException as exc:
                logger.warning("Reset pulse failed: %s", exc)

    def _serial_reader(self) -> None:
        buffer = ""
        while self._running:
            try:
                if self._ser is None or not self._ser.is_open:
                    self._ser = self._open_serial()
                    if self._ser is None:
                        time.sleep(2.0)
                        continue
                chunk = self._ser.read(512)
                if chunk:
                    try:
                        text = chunk.decode("utf-8", errors="replace")
                    except Exception:  # noqa: BLE001
                        text = ""
                    buffer += text
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        self._handle_line(line)
            except serial.SerialException as exc:
                logger.warning("Serial error: %s", exc)
                self._ser = None
                time.sleep(2.0)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Serial reader crashed: %s", exc)
                time.sleep(2.0)

    def _writer(self) -> None:
        while self._running:
            try:
                line = self._tx_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            with self.serial_lock:
                if self._ser is not None and self._ser.is_open:
                    try:
                        self._ser.write((line + "\n").encode("utf-8"))
                    except serial.SerialException as exc:
                        logger.warning("Write failed: %s", exc)
                        self._tx_queue.put(line)

    def _heartbeat(self) -> None:
        while self._running:
            time.sleep(HEARTBEAT_SECONDS)
            if self.device_id is None:
                self._reset_probe()
                continue
            if self._ser is not None and self._ser.is_open:
                self._send_json({"type": "ping"})
                self.register_on_gateway()

    def start(self) -> None:
        self._running = True
        self._ser = self._open_serial()
        threading.Thread(target=self._serial_reader, daemon=True, name="esp32-reader").start()
        threading.Thread(target=self._writer, daemon=True, name="esp32-writer").start()
        threading.Thread(target=self._heartbeat, daemon=True, name="esp32-heartbeat").start()
        # Probe immediately if the board booted before we attached.
        threading.Timer(1.0, self._reset_probe).start()
        logger.info("Bridge started on %s -> %s", self.com_port, self.gateway_url)

    def stop(self) -> None:
        self._running = False
        with self.serial_lock:
            if self._ser is not None and self._ser.is_open:
                self._ser.close()
                self._ser = None
        self._client.close()

    def status(self) -> dict:
        return {
            "ok": True,
            "com_port": self.com_port,
            "device_id": self.device_id,
            "serial_connected": bool(self._ser is not None and self._ser.is_open),
            "gateway_url": self.gateway_url,
            "events_count": len(self._events),
        }


def _resolve_wsl_ip() -> str | None:
    """Return the first IPv4 of the WSL Ubuntu distro (gateway runs there), else None."""
    import subprocess

    try:
        out = subprocess.run(
            ["wsl.exe", "-d", "Ubuntu-24.04", "-e", "hostname", "-I"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
        for part in out.split():
            if part.count(".") == 3 and all(p.isdigit() for p in part.split(".")):
                return part
    except Exception:  # noqa: BLE001
        return None
    return None


def resolve_gateway_url(preferred: str) -> str:
    """Pick a reachable gateway base: configured URL first, then WSL IP fallback."""
    candidates = [preferred]
    if "127.0.0.1" in preferred:
        wsl = _resolve_wsl_ip()
        if wsl:
            candidates.append(f"http://{wsl}:8780")
    for base in candidates:
        try:
            resp = httpx.get(f"{base}/health", timeout=1.0)
            if resp.status_code == 200:
                return base
        except httpx.HTTPError:
            continue
    return preferred


def _env(key: str, default: str) -> str:
    dotenv: dict[str, str] = {}
    env_path = Path(os.getcwd()) / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                dotenv[k.strip()] = v.strip()
    return os.environ.get(key, dotenv.get(key, default))


def main() -> int:
    com_port = sys.argv[1] if len(sys.argv) > 1 else _env("DSH_ESP32S3_COM", DEFAULT_COM)
    gateway_url = resolve_gateway_url(
        _env("DSH_XIAOZHI_GATEWAY_URL", "http://127.0.0.1:8780").rstrip("/")
    )
    token = _env("DSH_ESP32_TOKEN", "").strip()

    bridge = Esp32Bridge(com_port=com_port, gateway_url=gateway_url, token=token)
    bridge.start()

    app = FastAPI(title="DSH ESP32-S3 Companion Bridge", version="0.1.0")

    @app.get("/health")
    def health() -> dict:
        return bridge.status()

    @app.get("/events")
    def events() -> dict:
        return {"events": list(bridge._events)}

    @app.post("/led")
    def led(cmd: LedCommand) -> JSONResponse:
        result = bridge.send_led(
            state=cmd.state,
            rgb=cmd.rgb,
            brightness=cmd.brightness,
        )
        return JSONResponse(result)

    @app.post("/lock")
    def lock() -> JSONResponse:
        return JSONResponse(bridge.lock_workstation())

    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8781, log_level="warning")
    bridge.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
