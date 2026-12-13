"""Structured speech input metadata shared by ASR providers."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

EMOTION_LABELS_ZH = {
    "happy": "开心",
    "sad": "难过",
    "angry": "生气",
    "neutral": "中性",
    "fearful": "害怕",
    "disgusted": "厌恶",
    "surprised": "惊讶",
    "unknown": "不确定",
}


@dataclass(frozen=True)
class SpeechObservation:
    """One ASR result plus optional paralinguistic context."""

    text: str
    provider: str = "deepseek"
    language: str | None = None
    emotion: str | None = None
    events: tuple[str, ...] = ()
    speaker_id: str | None = None
    speaker_similarity: float | None = None
    speaker_is_new: bool | None = None
    speaker_expires_at_ms: int | None = None
    speaker_retention_days: int | None = None
    speaker_observations: int | None = None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @classmethod
    def from_text(cls, text: str, *, provider: str = "deepseek") -> SpeechObservation:
        return cls(text=text.strip(), provider=provider)

    @property
    def has_context(self) -> bool:
        return bool(
            self.language
            or self.emotion
            or self.events
            or self.speaker_id
        )

    @property
    def emotion_zh(self) -> str | None:
        if not self.emotion:
            return None
        return EMOTION_LABELS_ZH.get(self.emotion.casefold())

    def context_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if self.language:
            payload["language"] = self.language
        if self.emotion:
            payload["emotion"] = self.emotion
            if self.emotion_zh:
                payload["emotion_zh"] = self.emotion_zh
        if self.events:
            payload["audio_events"] = list(self.events)
        if self.speaker_id:
            payload["speaker_id"] = self.speaker_id
        if self.speaker_similarity is not None:
            payload["speaker_similarity"] = round(self.speaker_similarity, 3)
        if self.speaker_is_new is not None:
            payload["speaker_is_new"] = self.speaker_is_new
        return payload

    def agent_context_payload(
        self, *, speaker_verified: bool | None = None
    ) -> dict[str, Any]:
        """Only the context the model may use in its answer.

        Speaker identity is decided by the gateway (it routes the session), so
        its id and confidence are deliberately withheld: exposing
        ``speaker_similarity`` made the model second-guess a match the program
        had already made, and answer "your voiceprint does not match" to the
        owner himself.
        """

        payload: dict[str, Any] = {}
        if self.language:
            payload["language"] = self.language
        if self.emotion:
            payload["emotion"] = self.emotion
            if self.emotion_zh:
                payload["emotion_zh"] = self.emotion_zh
        if self.events:
            payload["audio_events"] = list(self.events)
        # A conclusion, not a score: the gateway already matched the voice.
        if speaker_verified is True:
            payload["speaker"] = "verified_owner"
        elif speaker_verified is False:
            payload["speaker"] = "unrecognised"
        return payload

    def agent_prompt(self, *, speaker_verified: bool | None = None) -> str:
        """Add non-authoritative context without changing the transcript."""

        context = self.agent_context_payload(speaker_verified=speaker_verified)
        if not context:
            return self.text
        encoded = json.dumps(context, ensure_ascii=False)
        return f"<speech_context>{encoded}</speech_context>\n\n{self.text}"
