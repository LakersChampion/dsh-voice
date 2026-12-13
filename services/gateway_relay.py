"""Windows-side TCP relay: expose the WSL Xiaozhi gateway on a clean local port.

Why: the legacy `netsh portproxy 0.0.0.0:8780 -> 127.0.0.1:8780` rule self-loops
(cannot be fixed without admin), so we relay a free port (default 8782) straight
to the WSL Ubuntu gateway (default port 8780).

Usage:
    .venv/Scripts/python.exe services/gateway_relay.py [listen_port]

This lets an Android phone reach the gateway over USB with:
    adb reverse tcp:8782 tcp:8782
    http://localhost:8782/...   (localhost = secure context -> mic/camera allowed)
"""

from __future__ import annotations

import socket
import subprocess
import sys
import threading


def resolve_wsl_ip() -> str:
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
        pass
    return "172.31.148.229"


def pipe(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            src.close()
        except OSError:
            pass
        try:
            dst.close()
        except OSError:
            pass


def handle(client: socket.socket, target_ip: str, target_port: int) -> None:
    try:
        upstream = socket.create_connection((target_ip, target_port), timeout=5)
    except OSError as exc:
        print(f"relay: cannot reach {target_ip}:{target_port}: {exc}", flush=True)
        client.close()
        return
    # The 5s timeout above is only for establishing the connection. Leaving it
    # in place makes recv() raise after 5s of idle traffic, which kills every
    # WebSocket on the first quiet window. Block indefinitely once connected.
    upstream.settimeout(None)
    client.settimeout(None)
    threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
    threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()


def main() -> int:
    listen_port = int(sys.argv[1]) if len(sys.argv) > 1 else 8782
    target_port = int(sys.argv[2]) if len(sys.argv) > 2 else 8780
    target_ip = resolve_wsl_ip()
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", listen_port))
    server.listen(64)
    print(f"relay listening 0.0.0.0:{listen_port} -> {target_ip}:{target_port}", flush=True)
    while True:
        client, _addr = server.accept()
        threading.Thread(
            target=handle, args=(client, target_ip, target_port), daemon=True
        ).start()


if __name__ == "__main__":
    raise SystemExit(main())
