from __future__ import annotations

import base64
import json

import httpx
import pytest

from dsh_voice.config import DoubaoSpeechConfig
from dsh_voice.doubao_tts import DoubaoSpeechClient, split_doubao_text
from dsh_voice.errors import DoubaoApiError


def test_streams_pcm_and_sends_voice_tone_and_rate() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        wire = "\n".join([
            json.dumps({
                "code": 0,
                "data": base64.b64encode(b"\x01\x02").decode("ascii"),
            }),
            json.dumps({
                "code": 0,
                "data": base64.b64encode(b"\x03\x04").decode("ascii"),
            }),
            json.dumps({"code": 20_000_000}),
        ])
        return httpx.Response(
            200,
            text=wire,
            headers={"content-type": "application/json"},
        )

    config = DoubaoSpeechConfig(
        enabled=True,
        api_key="test-key",
        voice="zh_female_vv_uranus_bigtts",
        emotion="温柔自然，像朋友聊天",
        speech_rate=12,
    )
    client = DoubaoSpeechClient(config, transport=httpx.MockTransport(handler))
    try:
        assert list(client.iter_pcm("你好")) == [b"\x01\x02", b"\x03\x04"]
    finally:
        client.close()

    request = requests[0]
    assert request.url.path == "/api/v3/tts/unidirectional"
    assert request.headers["x-api-key"] == "test-key"
    assert request.headers["x-api-resource-id"] == "seed-tts-2.0"
    body = json.loads(request.content)
    assert body["req_params"]["speaker"] == "zh_female_vv_uranus_bigtts"
    assert body["req_params"]["audio_params"]["speech_rate"] == 12
    assert json.loads(body["req_params"]["additions"]) == {
        "context_texts": ["温柔自然，像朋友聊天"],
    }


def test_splits_text_below_doubao_utf8_budget() -> None:
    text = "这是一个需要切分的句子。" * 100
    chunks = split_doubao_text(text)
    assert len(chunks) > 1
    assert all(len(chunk.encode("utf-8")) <= 1_000 for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == text


def test_raises_for_doubao_api_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=json.dumps({
                "code": 45_000_000,
                "message": "resource id is mismatched",
            }),
        )

    client = DoubaoSpeechClient(
        DoubaoSpeechConfig(enabled=True, api_key="test-key"),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(DoubaoApiError, match="45000000"):
            list(client.iter_pcm("你好"))
    finally:
        client.close()


def test_auto_emotion_omits_context_texts() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            text="\n".join([
                json.dumps({
                    "code": 0,
                    "data": base64.b64encode(b"\x00\x00").decode("ascii"),
                }),
                json.dumps({"code": 20_000_000}),
            ]),
        )

    client = DoubaoSpeechClient(
        DoubaoSpeechConfig(
            enabled=True,
            api_key="test-key",
            emotion="auto",
        ),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert list(client.iter_pcm("你好")) == [b"\x00\x00"]
    finally:
        client.close()
    body = json.loads(requests[0].content)
    assert "additions" not in body["req_params"]
