"""Volcengine Doubao Seed TTS 2.0 streaming client."""

from __future__ import annotations

import base64
import json
import logging
import uuid
from collections.abc import Iterator

import httpx

from .config import DoubaoSpeechConfig
from .errors import DoubaoApiError

logger = logging.getLogger(__name__)

_MAX_TEXT_BYTES = 1_000


class DoubaoSpeechClient:
    """Stream PCM16 audio from Volcengine's V3 unidirectional endpoint."""

    def __init__(
        self,
        config: DoubaoSpeechConfig,
        *,
        transport: httpx.BaseTransport | None = None,
    ):
        if not config.api_key:
            raise DoubaoApiError("DOUBAO_API_KEY is required for Doubao TTS.")
        self.config = config
        self._client = httpx.Client(
            timeout=httpx.Timeout(config.request_timeout_seconds, connect=10.0),
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def tts_segments(self, text: str) -> Iterator[tuple[str, Iterator[bytes]]]:
        for segment in split_doubao_text(text):
            yield segment, self.iter_pcm(segment)

    def iter_pcm(self, text: str) -> Iterator[bytes]:
        payload = {
            "user": {"uid": self.config.user_id},
            "req_params": {
                "text": text,
                "speaker": self.config.voice,
                "audio_params": {
                    "format": "pcm",
                    "sample_rate": self.config.sample_rate,
                    "speech_rate": self.config.speech_rate,
                },
            },
        }
        emotion = self.config.emotion.strip()
        if emotion and emotion.casefold() != "auto":
            payload["req_params"]["additions"] = json.dumps(
                {"context_texts": [emotion]},
                ensure_ascii=False,
            )
        headers = {
            "X-Api-Key": self.config.api_key or "",
            "X-Api-Resource-Id": self.config.resource_id,
            "X-Api-Request-Id": str(uuid.uuid4()),
            "content-type": "application/json",
            "user-agent": "dsh-voice/0.1",
        }
        yielded = False
        with self._client.stream(
            "POST",
            f"{self.config.base_url}/api/v3/tts/unidirectional",
            headers=headers,
            json=payload,
        ) as response:
            if response.status_code != 200:
                response.read()
                raise DoubaoApiError(
                    "Doubao TTS failed with HTTP "
                    f"{response.status_code}: {response.text[:500]}"
                )
            for line in response.iter_lines():
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise DoubaoApiError(
                        f"Doubao TTS returned invalid NDJSON: {line[:200]}"
                    ) from exc
                code = event.get("code")
                if code == 20_000_000:
                    break
                if code not in (None, 0):
                    message = event.get("message") or "unknown error"
                    raise DoubaoApiError(
                        f"Doubao TTS error {code}: {message}"
                    )
                encoded = event.get("data")
                if encoded:
                    try:
                        audio = base64.b64decode(encoded, validate=True)
                    except (ValueError, TypeError) as exc:
                        raise DoubaoApiError(
                            "Doubao TTS returned invalid base64 audio."
                        ) from exc
                    if audio:
                        yielded = True
                        yield audio
        if not yielded:
            raise DoubaoApiError("Doubao TTS returned no audio.")


def split_doubao_text(
    text: str,
    max_bytes: int = _MAX_TEXT_BYTES,
) -> list[str]:
    """Split text below the Doubao per-request UTF-8 byte budget."""

    normalized = " ".join(text.split()).strip()
    if not normalized:
        return []
    if len(normalized.encode("utf-8")) <= max_bytes:
        return [normalized]

    sentences = [
        item for item in _split_sentences(normalized) if item.strip()
    ]
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        candidate = current + sentence
        if len(candidate.encode("utf-8")) <= max_bytes:
            current = candidate
            continue
        if current:
            chunks.append(current.strip())
            current = ""
        if len(sentence.encode("utf-8")) <= max_bytes:
            current = sentence
        else:
            chunks.extend(_split_by_bytes(sentence, max_bytes))
    if current.strip():
        chunks.append(current.strip())
    return [chunk for chunk in chunks if chunk]


def _split_sentences(text: str) -> list[str]:
    output: list[str] = []
    start = 0
    for index, character in enumerate(text):
        if character in "。！？!?；;\n":
            output.append(text[start : index + 1])
            start = index + 1
    if start < len(text):
        output.append(text[start:])
    return output


def _split_by_bytes(text: str, max_bytes: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for character in text:
        if current and len((current + character).encode("utf-8")) > max_bytes:
            chunks.append(current)
            current = character
        else:
            current += character
    if current:
        chunks.append(current)
    return chunks
