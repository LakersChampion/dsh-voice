"""Synthesize and play one Doubao Seed TTS 2.0 test sentence."""

from __future__ import annotations

from dsh_voice.audio import AudioPlayer
from dsh_voice.config import load_config
from dsh_voice.doubao_tts import DoubaoSpeechClient


def main() -> int:
    config = load_config("config.toml")
    if not config.doubao_tts.usable:
        raise SystemExit(
            "Doubao TTS is not enabled. Fill DOUBAO_API_KEY in .env and set "
            "DOUBAO_TTS_ENABLED=true."
        )
    print(
        f"Doubao voice={config.doubao_tts.voice} "
        f"rate={config.doubao_tts.speech_rate}"
    )
    client = DoubaoSpeechClient(config.doubao_tts)
    player = AudioPlayer(config.audio)
    try:
        completed = player.play_pcm_stream(
            client.iter_pcm("你好，我是豆包语音合成大模型二点零，现在测试自然聊天语气。"),
            source_rate=24_000,
        )
        print(f"DOUBAO_TTS_PLAYBACK_COMPLETED={completed}")
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
