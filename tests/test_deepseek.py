from __future__ import annotations

import io
import json
import wave

import httpx
import numpy as np
import pytest

from dsh_voice.config import DeepSeekConfig
from dsh_voice.deepseek import (
    DeepSeekSpeechClient,
    billed_character_units,
    split_tts_text,
)
from dsh_voice.errors import NoTranscriptError


def test_transcribe_posts_wav_and_returns_text() -> None:
    wav = _wav_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/tools/asr"
        assert request.headers["authorization"] == "Bearer key"
        assert b"RIFF" in request.content
        assert wav in request.content
        return httpx.Response(200, json={"text": "hello"})

    client = DeepSeekSpeechClient(
        DeepSeekConfig(api_key="key"),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert client.transcribe(wav) == "hello"
    finally:
        client.close()


def test_tts_streams_pcm() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert request.url.path == "/v1/tools/tts"
        assert payload["format"] == "pcm"
        assert payload["voice_id"] == "stella"
        return httpx.Response(
            200,
            content=b"\x01\x00\x02\x00",
            headers={"content-type": "application/octet-stream"},
        )

    client = DeepSeekSpeechClient(
        DeepSeekConfig(api_key="key"),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert b"".join(client.iter_tts_pcm("hello")) == b"\x01\x00\x02\x00"
    finally:
        client.close()


def test_chinese_billing_and_splitting() -> None:
    assert billed_character_units("你好, ok") == 8
    text = "你好。" * 1_500
    pieces = split_tts_text(text, max_units=4_000)
    assert len(pieces) > 1
    assert all(billed_character_units(piece) <= 4_000 for piece in pieces)
    assert "".join(pieces) == text


def test_invalid_wav_is_rejected_before_network() -> None:
    client = DeepSeekSpeechClient(DeepSeekConfig(api_key="key"))
    try:
        with pytest.raises(Exception, match="valid WAV"):
            client.transcribe(b"not a wav")
    finally:
        client.close()


def test_blank_asr_result_is_a_non_fatal_no_transcript_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "   "})

    client = DeepSeekSpeechClient(
        DeepSeekConfig(api_key="key"),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(NoTranscriptError, match="no transcript"):
            client.transcribe(_wav_bytes())
    finally:
        client.close()


def _wav_bytes() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(np.zeros(160, dtype="<i2").tobytes())
    return output.getvalue()
