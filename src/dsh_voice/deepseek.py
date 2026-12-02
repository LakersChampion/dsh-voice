"""DeepSeek speech recognition and synthesis clients."""

from __future__ import annotations

import io
import json
import wave
from collections.abc import Iterator

import httpx

from .config import DeepSeekConfig
from .errors import DeepSeekApiError, NoTranscriptError


class DeepSeekSpeechClient:
    """Use the official DeepSeek ASR and TTS HTTP APIs."""

    def __init__(
        self,
        config: DeepSeekConfig,
        *,
        transport: httpx.BaseTransport | None = None,
    ):
        if not config.api_key:
            raise DeepSeekApiError(
                "DEEPSEEK_API_KEY is required for speech recognition and synthesis."
            )
        self.config = config
        self._client = httpx.Client(
            headers={
                "Authorization": f"Bearer {config.api_key}",
                "User-Agent": "dsh-voice/0.1",
            },
            timeout=httpx.Timeout(
                config.request_timeout_seconds,
                connect=20.0,
                read=config.request_timeout_seconds,
                write=60.0,
                pool=20.0,
            ),
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def transcribe(self, wav_bytes: bytes) -> str:
        """Transcribe one complete 16 kHz mono PCM16 WAV recording."""

        if not wav_bytes:
            raise DeepSeekApiError("Cannot transcribe an empty recording.")
        _validate_asr_wav(wav_bytes)
        response = self._client.post(
            f"{self.config.base_url}/v1/tools/asr",
            files={"file": ("utterance.wav", wav_bytes, "audio/wav")},
        )
        if response.status_code != 200:
            raise _api_error("ASR", response)
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise DeepSeekApiError(
                "DeepSeek ASR returned a malformed JSON response."
            ) from exc
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise NoTranscriptError("DeepSeek ASR returned no transcript.")
        return text.strip()

    def iter_tts_pcm(self, text: str) -> Iterator[bytes]:
        """Stream raw 24 kHz PCM16 for one text segment."""

        if not text.strip():
            return
        payload = {
            "text": text,
            "voice_id": self.config.tts_voice,
            "format": "pcm",
            "filter_markdown": True,
        }
        with self._client.stream(
            "POST",
            f"{self.config.base_url}/v1/tools/tts",
            json=payload,
        ) as response:
            if response.status_code != 200:
                response.read()
                raise _api_error("TTS", response)
            content_type = response.headers.get("content-type", "").casefold()
            if "application/json" in content_type:
                response.read()
                raise DeepSeekApiError(
                    "DeepSeek TTS returned a JSON error instead of PCM audio."
                )
            yielded = False
            for chunk in response.iter_bytes():
                if chunk:
                    yielded = True
                    yield chunk
            if not yielded:
                raise DeepSeekApiError("DeepSeek TTS returned no audio.")

    def tts_segments(self, text: str) -> Iterator[tuple[str, Iterator[bytes]]]:
        """Split a reply into valid API-sized TTS requests."""

        for segment in split_tts_text(text):
            yield segment, self.iter_tts_pcm(segment)


def _api_error(operation: str, response: httpx.Response) -> DeepSeekApiError:
    message = ""
    try:
        payload = response.json()
        candidate = payload.get("error", payload)
        if isinstance(candidate, dict):
            message = str(candidate.get("message", ""))
        elif isinstance(candidate, str):
            message = candidate
    except ValueError:
        message = response.text[:500]
    message = message.strip()
    suffix = f": {message}" if message else ""
    return DeepSeekApiError(
        f"DeepSeek {operation} failed with HTTP {response.status_code}{suffix}"
    )


def _validate_asr_wav(wav_bytes: bytes) -> None:
    if len(wav_bytes) > 8 * 1024 * 1024:
        raise DeepSeekApiError("ASR recording exceeds the 8 MiB API limit.")
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            rate = wav.getframerate()
            duration = wav.getnframes() / rate
    except (wave.Error, EOFError) as exc:
        raise DeepSeekApiError("ASR input is not a valid WAV file.") from exc
    if channels != 1 or width != 2:
        raise DeepSeekApiError("ASR input must be mono 16-bit PCM WAV.")
    if rate not in {8_000, 16_000, 22_050, 24_000, 32_000, 44_100, 48_000}:
        raise DeepSeekApiError(f"ASR sample rate {rate} Hz is not supported.")
    if duration > 120:
        raise DeepSeekApiError("ASR recording exceeds the 120 second API limit.")


def billed_character_units(text: str) -> int:
    """Approximate the official Chinese-character billing rule."""

    return sum(2 if "\u3400" <= character <= "\u9fff" else 1 for character in text)


def split_tts_text(text: str, max_units: int = 4500) -> list[str]:
    """Split speech text below the TTS request limit, preferring sentence edges."""

    normalized = " ".join(text.split()).strip()
    if not normalized:
        return []
    if billed_character_units(normalized) <= max_units:
        return [normalized]

    chunks: list[str] = []
    current: list[str] = []
    current_units = 0
    boundary_chars = set("。！？!?；;\n")

    for character in normalized:
        units = 2 if "\u3400" <= character <= "\u9fff" else 1
        if current and current_units + units > max_units:
            split_at = _last_boundary(current)
            if split_at >= 0:
                chunks.append("".join(current[: split_at + 1]).strip())
                leftover = current[split_at + 1 :]
                current = leftover
                current_units = billed_character_units("".join(current))
            else:
                chunks.append("".join(current).strip())
                current = []
                current_units = 0
        current.append(character)
        current_units += units
        if character in boundary_chars and current_units >= max_units * 0.75:
            chunks.append("".join(current).strip())
            current = []
            current_units = 0

    if current:
        chunks.append("".join(current).strip())
    return [chunk for chunk in chunks if chunk]


def _last_boundary(characters: list[str]) -> int:
    for index in range(len(characters) - 1, -1, -1):
        if characters[index] in "。！？!?；;，,":
            return index
    return -1
