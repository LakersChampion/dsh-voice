"""Preview official Doubao 2.0 voices that fit a calm mechanical persona."""

from __future__ import annotations

from dsh_voice.audio import AudioPlayer
from dsh_voice.config import load_config
from dsh_voice.doubao_tts import DoubaoSpeechClient

CANDIDATES = (
    ("冷峻上司", "ICL_uranus_zh_male_lengjunshangsi_tob"),
    ("高冷沉稳", "zh_male_gaolengchenwen_uranus_bigtts"),
    ("深夜播客", "zh_male_shenyeboke_uranus_bigtts"),
    ("磁性解说男声", "zh_male_cixingjieshuonan_uranus_bigtts"),
    ("译制片男", "zh_male_yizhipiannan_uranus_bigtts"),
)

TEXT = (
    "警告。检测到新的语音指令。系统保持在线，"
    "所有记忆模块运行正常。请说明你的需求。"
)


def main() -> int:
    config = load_config("config.toml")
    if not config.doubao_tts.usable:
        raise SystemExit("Doubao TTS is not enabled in .env")
    player = AudioPlayer(config.audio)
    for label, voice in CANDIDATES:
        print(f"\nPreviewing {label}: {voice}")
        voice_config = config.doubao_tts.model_copy(update={
            "voice": voice,
            "speech_rate": -8,
            "emotion": (
                "像科幻电影里的超级计算机，冷静克制，低沉平稳，"
                "几乎无情绪，停顿精确，轻微电子机械感，不要播音腔"
            ),
        })
        client = DoubaoSpeechClient(voice_config)
        try:
            player.play_pcm_stream(client.iter_pcm(TEXT), source_rate=24_000)
        finally:
            client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
