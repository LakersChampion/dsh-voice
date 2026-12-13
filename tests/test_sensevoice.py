from __future__ import annotations

from pathlib import Path

import httpx

from dsh_voice.config import SpeechInputConfig
from dsh_voice.sensevoice import SenseVoiceSpeechClient, resolve_model_reference
from services.sensevoice_service import parse_sensevoice_result


def test_resolve_model_reference_maps_modelscope_id_to_cached_snapshot(
    tmp_path: Path,
) -> None:
    snapshot = tmp_path / "models" / "iic--SenseVoiceSmall" / "snapshots" / "master"
    snapshot.mkdir(parents=True)

    assert resolve_model_reference("iic/SenseVoiceSmall", tmp_path) == str(snapshot)


def test_resolve_model_reference_keeps_registered_names_and_paths(tmp_path: Path) -> None:
    # FunASR accepts the short registry key and local paths as they are.
    assert resolve_model_reference("SenseVoiceSmall", tmp_path) == "SenseVoiceSmall"
    local = tmp_path / "my-model"
    local.mkdir()
    assert resolve_model_reference(str(local), tmp_path) == str(local)


def test_resolve_model_reference_keeps_id_when_cache_is_missing(tmp_path: Path) -> None:
    assert (
        resolve_model_reference("iic/SenseVoiceSmall", tmp_path)
        == "iic/SenseVoiceSmall"
    )


def test_parse_sensevoice_tags() -> None:
    parsed = parse_sensevoice_result(
        "<|zh|><|ANGRY|><|Speech|><|withitn|>我现在真的很生气。"
    )

    assert parsed["text"] == "我现在真的很生气。"
    assert parsed["language"] == "zh"
    assert parsed["emotion"] == "angry"
    assert parsed["events"] == []


def test_sensevoice_client_returns_structured_observation(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/transcribe"
        assert request.headers["x-sensevoice-language"] == "auto"
        return httpx.Response(
            200,
            json={
                "text": "今天有点累。",
                "language": "zh",
                "emotion": "sad",
                "events": ["Breath"],
                "speaker_id": "spk-test",
                "speaker_similarity": 0.81,
                "speaker_is_new": False,
                "speaker_retention_days": 7,
            },
        )

    client = SenseVoiceSpeechClient(
        SpeechInputConfig(autostart=False),
        transport=httpx.MockTransport(handler),
    )
    monkeypatch.setattr(client, "_ensure_service", lambda: True)
    try:
        observation = client.transcribe(b"RIFF-test")
    finally:
        client.close()

    assert observation.text == "今天有点累。"
    assert observation.provider == "sensevoice"
    assert observation.language == "zh"
    assert observation.emotion == "sad"
    assert observation.events == ("Breath",)
    assert observation.speaker_id == "spk-test"
    assert observation.speaker_similarity == 0.81
    assert observation.speaker_is_new is False
    assert observation.speaker_retention_days == 7


def test_sensevoice_client_falls_back_to_deepseek(monkeypatch) -> None:
    class Fallback:
        def transcribe(self, _wav_bytes: bytes) -> str:
            return "fallback transcript"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="offline")

    client = SenseVoiceSpeechClient(
        SpeechInputConfig(autostart=False),
        fallback=Fallback(),
        transport=httpx.MockTransport(handler),
    )
    monkeypatch.setattr(client, "_ensure_service", lambda: True)
    try:
        observation = client.transcribe(b"RIFF-test")
    finally:
        client.close()

    assert observation.text == "fallback transcript"
    assert observation.provider == "deepseek-fallback"
