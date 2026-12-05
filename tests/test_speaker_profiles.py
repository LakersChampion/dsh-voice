from __future__ import annotations

import sqlite3

import numpy as np

from dsh_voice.speaker_profiles import SpeakerProfileStore


def test_speaker_profile_matches_and_extends_retention(tmp_path) -> None:
    store = SpeakerProfileStore(
        tmp_path / "speakers.sqlite",
        initial_ttl_days=3,
        threshold=0.6,
    )
    now = 1_800_000_000_000
    try:
        first = store.identify_or_create(np.array([1.0, 0.0]), now_ms=now)
        second = store.identify_or_create(
            np.array([0.99, 0.01]),
            now_ms=now + 86_400_000,
        )
        other = store.identify_or_create(
            np.array([0.0, 1.0]),
            now_ms=now + 86_400_001,
        )
    finally:
        store.close()

    assert first.is_new is True
    assert second.profile_id == first.profile_id
    assert second.observations == 2
    assert second.distinct_days == 2
    assert second.retention_days == 7
    assert other.profile_id != first.profile_id


def test_expired_speaker_profiles_are_removed(tmp_path) -> None:
    path = tmp_path / "speakers.sqlite"
    store = SpeakerProfileStore(path, initial_ttl_days=3, threshold=0.6)
    now = 1_800_000_000_000
    try:
        profile = store.identify_or_create(np.array([1.0, 0.0]), now_ms=now)
        assert store.cleanup_expired(now + 4 * 86_400_000) == 1
    finally:
        store.close()

    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT COUNT(*) FROM speaker_profiles WHERE profile_id = ?",
            (profile.profile_id,),
        ).fetchone()
    assert row[0] == 0
