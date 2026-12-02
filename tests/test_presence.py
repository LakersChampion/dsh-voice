from __future__ import annotations

from dsh_voice import presence


def test_normalize_mac() -> None:
    assert presence.normalize_mac("aa-bb-cc-dd-ee-ff") == "AA:BB:CC:DD:EE:FF"


def test_discovery_filters_and_sorts(monkeypatch) -> None:
    monkeypatch.setattr(
        presence,
        "_windows_neighbors",
        lambda: [
            presence.Neighbor("192.168.1.20", "AA:BB:CC:DD:EE:02", "Stale", "Wi-Fi"),
            presence.Neighbor(
                "192.168.1.10", "AA:BB:CC:DD:EE:01", "Reachable", "Wi-Fi"
            ),
            presence.Neighbor("224.0.0.1", "01:00:5E:00:00:01", "Reachable", "Wi-Fi"),
            presence.Neighbor(
                "192.168.1.10", "AA:BB:CC:DD:EE:01", "Reachable", "Wi-Fi"
            ),
        ],
    )
    neighbors = presence.discover_neighbors()
    assert [item.mac for item in neighbors] == [
        "AA:BB:CC:DD:EE:01",
        "AA:BB:CC:DD:EE:02",
    ]
