"""21-emotion mapping engine bridging SenseVoice + DSH replies to Xiaozhi ESP32 LCD faces."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

XIAOZHI_EMOTIONS: dict[str, str] = {
    "neutral": "😶",
    "happy": "🙂",
    "laughing": "😆",
    "funny": "😜",
    "sad": "😢",
    "angry": "😠",
    "crying": "😭",
    "loving": "🥰",
    "embarrassed": "😳",
    "surprised": "😮",
    "shocked": "😱",
    "thinking": "🤔",
    "winking": "😉",
    "cool": "😎",
    "relaxed": "😌",
    "delicious": "😋",
    "kissy": "😘",
    "confident": "😏",
    "sleepy": "😴",
    "silly": "🤪",
    "confused": "😕",
}

_ALIASES: dict[str, str] = {
    "joy": "happy",
    "smile": "happy",
    "cheerful": "happy",
    "laugh": "laughing",
    "amused": "funny",
    "sorrow": "sad",
    "upset": "sad",
    "mad": "angry",
    "fearful": "shocked",
    "fear": "shocked",
    "disgusted": "confused",
    "love": "loving",
    "warm": "loving",
    "comfort": "loving",
    "shy": "embarrassed",
    "wow": "surprised",
    "think": "thinking",
    "wink": "winking",
    "chill": "relaxed",
    "calm": "relaxed",
    "yummy": "delicious",
    "food": "delicious",
    "kiss": "kissy",
    "proud": "confident",
    "tired": "sleepy",
    "night": "sleepy",
    "puzzled": "confused",
}

_REPLY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sleepy", ("晚安", "早点睡", "好梦", "快去睡", "困了", "睡个好觉")),
    ("delicious", ("好吃", "美味", "火锅", "奶茶", "烧烤", "夜宵", "食谱", "胃口", "流口水", "真香")),
    ("laughing", ("哈哈", "笑死", "太逗了", "哈哈哈", "噗嗤")),
    ("loving", ("辛苦了", "抱抱", "陪着你", "别难过", "照顾好自己", "摸摸", "心疼你", "爱你")),
    ("winking", ("嘿嘿", "猜猜", "悄悄", "小秘密", "懂你")),
    ("cool", ("帅气", "酷", "小菜一碟", "不在话下", "带你飞")),
    ("confident", ("搞定", "已经完成", "包在我身上", "没问题", "已打开", "已关闭", "已调整", "安排妥当")),
    ("surprised", ("哇塞", "居然", "没想到", "太神奇", "不可思议")),
    ("confused", ("没听清", "不太确定", "能再说一遍", "有点懵", "不太明白")),
    ("sad", ("很遗憾", "抱歉让你", "节哀", "确实挺难受")),
    ("relaxed", ("慢慢来", "不着急", "深呼吸", "放轻松", "休息一下")),
    ("happy", ("太好了", "开心", "恭喜", "真棒", "不错", "你好呀", "欢迎回来")),
)


@dataclass(frozen=True)
class XiaozhiEmotionPacket:
    """Payload fields for Xiaozhi `{"type": "llm", "emotion": ..., "text": ...}`."""

    emotion: str
    emoji: str

    def to_message(self, session_id: str) -> dict[str, str]:
        return {
            "session_id": session_id,
            "type": "llm",
            "emotion": self.emotion,
            "text": self.emoji,
        }


def normalize_xiaozhi_emotion(name: str | None, *, default: str = "neutral") -> str:
    if not name:
        return default
    cleaned = name.strip().lower()
    if cleaned in XIAOZHI_EMOTIONS:
        return cleaned
    if cleaned in _ALIASES:
        return _ALIASES[cleaned]
    return default


def emotion_packet(name: str | None) -> XiaozhiEmotionPacket:
    normalized = normalize_xiaozhi_emotion(name)
    return XiaozhiEmotionPacket(
        emotion=normalized,
        emoji=XIAOZHI_EMOTIONS[normalized],
    )


def infer_xiaozhi_emotion(
    reply_text: str,
    *,
    user_emotion: str | None = None,
    audio_events: Iterable[str] = (),
) -> XiaozhiEmotionPacket:
    """Choose the best 21-emotion LCD expression from reply semantics + SenseVoice cues."""

    text = (reply_text or "").strip()
    events = {str(item).strip().lower() for item in audio_events if item}
    vocal = (user_emotion or "").strip().lower()

    # Empathetic override: never flash a laughing face if the speaker is crying/sad.
    if "crying" in events or vocal in {"sad", "fearful"}:
        for key in ("loving", "relaxed", "sad"):
            if any(word in text for word in dict(_REPLY_RULES).get(key, ())):
                return emotion_packet(key)
        return emotion_packet("loving")

    for target, keywords in _REPLY_RULES:
        if any(keyword in text for keyword in keywords):
            return emotion_packet(target)

    if "laughter" in events:
        return emotion_packet("laughing")
    if "applause" in events:
        return emotion_packet("cool")
    if "sigh" in events:
        return emotion_packet("relaxed")

    if vocal == "happy":
        return emotion_packet("happy")
    if vocal == "surprised":
        return emotion_packet("surprised")
    if vocal == "angry":
        return emotion_packet("relaxed")

    if text.endswith(("？", "?")):
        return emotion_packet("winking")
    return emotion_packet("neutral")
