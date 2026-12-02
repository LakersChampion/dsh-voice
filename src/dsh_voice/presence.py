"""Discover candidate phone MAC addresses from the local neighbor table."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from ipaddress import IPv4Address

from .errors import DshVoiceError

_MAC_RE = re.compile(r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}")


@dataclass(frozen=True)
class Neighbor:
    """One IPv4 neighbor entry visible from the host."""

    ip: str
    mac: str
    state: str
    interface: str | None


def normalize_mac(value: str) -> str:
    """Return one canonical colon-separated MAC address."""

    compact = re.sub(r"[^0-9A-Fa-f]", "", value).upper()
    if len(compact) != 12:
        raise DshVoiceError(f"Invalid MAC address: {value}")
    return ":".join(compact[index : index + 2] for index in range(0, 12, 2))


def discover_neighbors() -> list[Neighbor]:
    """Read active and cached IPv4 neighbors, excluding unusable addresses."""

    if os.name == "nt":
        entries = _windows_neighbors()
    else:
        entries = _linux_neighbors()
    unique: dict[str, Neighbor] = {}
    for entry in entries:
        try:
            ip = IPv4Address(entry.ip)
        except ValueError:
            continue
        if ip.is_multicast or ip.is_loopback or ip.is_unspecified:
            continue
        mac = entry.mac.upper().replace("-", ":")
        if mac in {"00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF"} or mac.startswith(
            "01:00:5E"
        ):
            continue
        unique.setdefault(
            mac,
            Neighbor(ip=str(ip), mac=mac, state=entry.state, interface=entry.interface),
        )
    rank = {"reachable": 0, "delay": 1, "probe": 2, "stale": 3}
    return sorted(
        unique.values(),
        key=lambda item: (
            rank.get(item.state.casefold(), 9),
            tuple(int(part) for part in item.ip.split(".")),
        ),
    )


def _windows_neighbors() -> list[Neighbor]:
    script = (
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
        "Get-NetNeighbor -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
        "Where-Object { $_.LinkLayerAddress -and $_.LinkLayerAddress -notmatch '^00-00-00-00-00-00$' } | "
        "Select-Object IPAddress,LinkLayerAddress,"
        "@{Name='State';Expression={$_.State.ToString()}},InterfaceAlias | "
        "ConvertTo-Json -Compress"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DshVoiceError(f"Cannot inspect Windows neighbors: {exc}") from exc
    if result.returncode != 0:
        raise DshVoiceError(
            f"Cannot inspect Windows neighbors: {result.stderr.strip() or result.stdout.strip()}"
        )
    text = result.stdout.strip()
    if not text:
        return []
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DshVoiceError(
            "Windows neighbor discovery returned invalid JSON."
        ) from exc
    rows = raw if isinstance(raw, list) else [raw]
    neighbors: list[Neighbor] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ip = row.get("IPAddress")
        mac = row.get("LinkLayerAddress")
        if (
            not isinstance(ip, str)
            or not isinstance(mac, str)
            or not _MAC_RE.fullmatch(mac)
        ):
            continue
        neighbors.append(
            Neighbor(
                ip=ip,
                mac=mac,
                state=str(row.get("State", "unknown")),
                interface=row.get("InterfaceAlias"),
            )
        )
    return neighbors


def _linux_neighbors() -> list[Neighbor]:
    try:
        result = subprocess.run(
            ["ip", "neigh", "show"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DshVoiceError(f"Cannot inspect Linux neighbors: {exc}") from exc
    neighbors: list[Neighbor] = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) < 2:
            continue
        try:
            mac_index = next(
                index for index, value in enumerate(fields) if _MAC_RE.fullmatch(value)
            )
        except StopIteration:
            continue
        state = fields[mac_index + 1] if mac_index + 1 < len(fields) else "unknown"
        neighbors.append(
            Neighbor(
                ip=fields[0],
                mac=fields[mac_index],
                state=state,
                interface=fields[fields.index("dev") + 1] if "dev" in fields else None,
            )
        )
    return neighbors
