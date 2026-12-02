from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from dsh_voice.config import TurnDetectionConfig
from dsh_voice.turn_detection import PipecatTurnDetector, SpeechProfileStore


def test_speech_profile_learns_from_a_premature_endpoint(tmp_path: Path) -> None:
    store = SpeechProfileStore(tmp_path / "speech-profile.sqlite")
    try:
        event_id = store.record_endpoint(
            probability=0.82,
            silence_ms=300,
            now=100.0,
        )
        assert event_id > 0
        assert store.observe_next_transcript(
            "等一下，我还没说完。",
            fallback_threshold=0.55,
            fallback_wait_ms=3500,
            continuation_window_seconds=8,
            now=103.0,
        )
        snapshot = store.snapshot(
            fallback_threshold=0.55,
            fallback_wait_ms=3500,
        )
        assert snapshot["threshold"] == pytest.approx(0.59)
        assert snapshot["max_wait_ms"] == 3800
        assert snapshot["corrections"] == 1
        assert snapshot["observations"] == 1
    finally:
        store.close()


def test_speech_profile_ignores_an_unrelated_next_utterance(
    tmp_path: Path,
) -> None:
    store = SpeechProfileStore(tmp_path / "speech-profile.sqlite")
    try:
        store.record_endpoint(0.9, 500, now=100.0)
        assert not store.observe_next_transcript(
            "明天天气怎么样？",
            fallback_threshold=0.55,
            fallback_wait_ms=3500,
            continuation_window_seconds=8,
            now=102.0,
        )
        snapshot = store.snapshot(
            fallback_threshold=0.55,
            fallback_wait_ms=3500,
        )
        assert snapshot["threshold"] == 0.55
        assert snapshot["corrections"] == 0
    finally:
        store.close()


def test_speech_profile_is_safe_from_the_barge_in_listener_thread(
    tmp_path: Path,
) -> None:
    store = SpeechProfileStore(tmp_path / "speech-profile.sqlite")
    try:
        def read_and_record(index: int) -> float:
            store.record_endpoint(0.7 + index / 100, 300, now=100 + index)
            return store.threshold(0.55)

        with ThreadPoolExecutor(max_workers=4) as pool:
            values = list(pool.map(read_and_record, range(8)))
        assert len(values) == 8
        assert store.snapshot(
            fallback_threshold=0.55,
            fallback_wait_ms=3500,
        )["observations"] == 8
    finally:
        store.close()


def test_pipecat_detector_maps_service_prediction(
    monkeypatch,
    tmp_path: Path,
) -> None:
    config = TurnDetectionConfig(
        service_url="http://127.0.0.1:8765",
        profile_database_path=tmp_path / "speech-profile.sqlite",
    )
    detector = PipecatTurnDetector(config)

    class Response:
        status_code = 200
        text = ""

        @staticmethod
        def json():
            return {
                "complete": True,
                "probability": 0.88,
                "model": "pipecat-smart-turn-v3.2",
            }

    class Client:
        @staticmethod
        def post(*_args, **_kwargs):
            return Response()

        @staticmethod
        def close():
            return None

    monkeypatch.setattr(detector, "_ensure_service", lambda: True)
    detector._client = Client()
    try:
        prediction = detector.predict(
            np.zeros(16_000, dtype=np.int16),
            16_000,
        )
        assert prediction is not None
        assert prediction.complete
        assert prediction.probability == 0.88
        assert prediction.model == "pipecat-smart-turn-v3.2"
    finally:
        detector.close()
