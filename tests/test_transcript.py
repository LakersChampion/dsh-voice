from __future__ import annotations

import json

import httpx

from dsh_voice.config import DeepSeekConfig, TranscriptConfig
from dsh_voice.transcript import TranscriptRefiner, clean_transcript_text


def test_clean_transcript_removes_fillers_and_repetition() -> None:
    raw = "嗯。。。我我我想问一下，呃，明天几点开会？"

    assert clean_transcript_text(raw) == "我想问一下，明天几点开会？"


def test_clean_transcript_preserves_standalone_agreement() -> None:
    assert clean_transcript_text("嗯嗯。") == "嗯嗯。"


def test_clean_transcript_preserves_cantonese_wording() -> None:
    raw = "嗯，我而家返緊工，呃，今晚你想食乜嘢？"

    assert clean_transcript_text(raw) == "我而家返緊工，今晚你想食乜嘢？"


def test_semantic_refiner_extracts_intent_with_messages_api() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/anthropic/v1/messages"
        assert request.headers["x-api-key"] == "key"
        payload = json.loads(request.content)
        assert payload["temperature"] == 0.0
        assert payload["model"] == "deepseek-flash"
        assert "我想问一下" in payload["messages"][0]["content"]
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "我想问一下，明天几点开会？"}]},
        )

    refiner = TranscriptRefiner(
        DeepSeekConfig(api_key="key"),
        TranscriptConfig(min_refine_chars=1),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert refiner.process("嗯，我我我想问一下，呃，明天几点开会？") == (
            "我想问一下，明天几点开会？"
        )
    finally:
        refiner.close()


def test_semantic_refiner_falls_back_to_deterministic_cleanup() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "busy"}})

    refiner = TranscriptRefiner(
        DeepSeekConfig(api_key="key"),
        TranscriptConfig(min_refine_chars=1),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert refiner.process("嗯，呃，明天下午三点提醒我。") == (
            "明天下午三点提醒我。"
        )
    finally:
        refiner.close()


def test_incomplete_utterance_keeps_all_words_without_semantic_rewrite() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("incomplete speech must not be rewritten")

    refiner = TranscriptRefiner(
        DeepSeekConfig(api_key="key"),
        TranscriptConfig(min_refine_chars=1),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert refiner.process(
            "嗯，我有一个问题，如果我跟电脑同时在说话，就是说我电脑，比如说。"
        ) == "我有一个问题，如果我跟电脑同时在说话，就是说我电脑，比如说。"
    finally:
        refiner.close()


def test_semantic_rewrite_that_truncates_the_request_is_rejected() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "content": [
                    {"type": "text", "text": "明天下午三点"}
                ]
            },
        )

    refiner = TranscriptRefiner(
        DeepSeekConfig(api_key="key"),
        TranscriptConfig(min_refine_chars=1),
        transport=httpx.MockTransport(handler),
    )
    try:
        assert refiner.process(
            "嗯，明天下午三点提醒我带上电脑和耳机。"
        ) == "明天下午三点提醒我带上电脑和耳机。"
    finally:
        refiner.close()
