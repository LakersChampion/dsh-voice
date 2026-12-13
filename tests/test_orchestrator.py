from __future__ import annotations

import sqlite3

import numpy as np

from dsh_voice.audio import Recording
from dsh_voice.config import load_config
from dsh_voice.deepseek import DeepSeekSpeechClient
from dsh_voice.doubao_tts import DoubaoSpeechClient
from dsh_voice.orchestrator import VoiceAssistant
from dsh_voice.speech_input import SpeechObservation


class FakeRecorder:
    def record(self):
        return Recording(np.zeros(1_600, dtype=np.int16), 16_000, 0.1)


class FakeRecognizer:
    def transcribe(self, wav_bytes: bytes) -> str:
        assert wav_bytes.startswith(b"RIFF")
        return "hello DSH"


class FakeAgent:
    def __init__(self):
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def ask(self, text: str) -> str:
        assert text == "hello DSH"
        return "hello human"

    def close(self):
        self.closed = True


class FakeSpeaker:
    def __init__(self):
        self.played: list[bytes] = []

    def play_pcm_stream(self, chunks, *, source_rate: int = 24_000):
        assert source_rate == 24_000
        self.played.extend(chunks)


class FakeTts:
    def tts_segments(self, text: str):
        assert text == "hello human"
        yield text, iter([b"\x00\x00"])


class SequenceRecognizer:
    def __init__(self, transcripts: list[str]):
        self.transcripts = iter(transcripts)

    def transcribe(self, wav_bytes: bytes) -> str:
        assert wav_bytes.startswith(b"RIFF")
        return next(self.transcripts)


class SequenceAgent:
    def __init__(self):
        self.prompts: list[str] = []

    def ask(self, text: str) -> str:
        self.prompts.append(text)
        return "answer-" + text

    def close(self):
        return None


class SequenceTts:
    def tts_segments(self, text: str):
        yield text, iter([b"\x00\x00"])


class EmotionRecognizer:
    def transcribe(self, wav_bytes: bytes) -> SpeechObservation:
        assert wav_bytes.startswith(b"RIFF")
        return SpeechObservation(
            text="我现在有点生气。",
            provider="sensevoice",
            language="zh",
            emotion="angry",
            speaker_id="spk-test",
            speaker_similarity=0.81,
        )


class CapturingAgent:
    def __init__(self):
        self.prompt = ""

    def ask(self, text: str) -> str:
        self.prompt = text
        return "收到。"

    def close(self):
        return None


class InterruptingRecorder:
    def __init__(self):
        self.listens = 0

    def record(self):
        return Recording(np.zeros(1_600, dtype=np.int16), 16_000, 0.1)

    def listen_for_barge_in(self, playback_active, *, on_speech_start):
        assert playback_active.is_set()
        self.listens += 1
        if self.listens > 1:
            return None
        on_speech_start()
        return Recording(np.ones(1_600, dtype=np.int16), 16_000, 0.1)


class StoppableSpeaker:
    def __init__(self):
        self.stop_count = 0

    def play_pcm_stream(self, chunks, *, source_rate: int = 24_000):
        assert source_rate == 24_000
        list(chunks)
        return True

    def stop_playback(self):
        self.stop_count += 1


def test_end_to_end_orchestration_with_fakes(tmp_path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
api_key = "key"

[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[identity]
user_id = "user"
device_id = "device"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    speaker = FakeSpeaker()
    agent = FakeAgent()
    assistant = VoiceAssistant(
        config,
        recorder=FakeRecorder(),
        recognizer=FakeRecognizer(),
        agent=agent,
        speaker=speaker,
        tts=FakeTts(),
    )
    try:
        result = assistant.run_once()
    finally:
        assistant.close()
    assert result == ("hello DSH", "hello human")
    assert agent.started
    assert speaker.played == [b"\x00\x00"]


def test_barge_in_recording_is_processed_as_the_next_turn(tmp_path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
api_key = "key"

[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[identity]
user_id = "user"
device_id = "device"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    recorder = InterruptingRecorder()
    speaker = StoppableSpeaker()
    agent = SequenceAgent()
    assistant = VoiceAssistant(
        config,
        recorder=recorder,
        recognizer=SequenceRecognizer(["first", "stop"]),
        agent=agent,
        speaker=speaker,
        tts=SequenceTts(),
    )
    try:
        result = assistant.run_once()
    finally:
        assistant.close()
    assert result == ("stop", "answer-stop")
    assert agent.prompts == ["first", "stop"]
    assert speaker.stop_count >= 1


def test_multiline_agent_response_is_written_to_conversation_log(
    tmp_path,
) -> None:
    class MultilineAgent:
        def ask(self, _text: str) -> str:
            return "第一段回答。\n第二段回答还包含更多细节。"

        def close(self):
            return None

    class MultilineTts:
        def tts_segments(self, text: str):
            assert "第二段回答" in text
            yield text, iter([b"\x00\x00"])

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
api_key = "key"

[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    assistant = VoiceAssistant(
        config,
        recorder=FakeRecorder(),
        recognizer=FakeRecognizer(),
        agent=MultilineAgent(),
        speaker=FakeSpeaker(),
        tts=MultilineTts(),
    )
    try:
        assistant.run_once()
    finally:
        assistant.close()

    conversation = (config.storage.data_dir / "logs" / "conversation.log").read_text(
        encoding="utf-8"
    )
    assert "第一段回答。" in conversation
    assert "第二段回答还包含更多细节。" in conversation


def test_speech_emotion_is_passed_to_agent(tmp_path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
api_key = "key"

[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"

[speech_input]
speaker_min_seconds = 0.0
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    agent = CapturingAgent()
    assistant = VoiceAssistant(
        config,
        recorder=FakeRecorder(),
        recognizer=EmotionRecognizer(),
        agent=agent,
        speaker=FakeSpeaker(),
        tts=SequenceTts(),
    )
    try:
        assistant.run_once()
    finally:
        assistant.close()

    assert "<speech_context>" in agent.prompt
    assert '"emotion": "angry"' in agent.prompt
    assert "我现在有点生气。" in agent.prompt
    with sqlite3.connect(config.identity_fusion.database_path) as db:
        rows = db.execute(
            "SELECT profile_id, session_id, confidence FROM voice_events"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == "spk-test"
    assert rows[0][2] == 0.81


def test_doubao_tts_is_selected_only_when_usable(tmp_path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
api_key = "deepseek-key"

[doubao_tts]
enabled = true
api_key = "doubao-key"

[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    assistant = VoiceAssistant(
        load_config(config_path),
        recorder=FakeRecorder(),
        recognizer=FakeRecognizer(),
        agent=FakeAgent(),
        speaker=FakeSpeaker(),
    )
    try:
        assert isinstance(assistant.tts, DoubaoSpeechClient)
    finally:
        assistant.close()

    fallback_path = tmp_path / "fallback.toml"
    fallback_path.write_text(
        f"""
[deepseek]
api_key = "deepseek-key"

[doubao_tts]
enabled = true
api_key = ""

[dsh]
home = "{(tmp_path / "fallback-dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[storage]
data_dir = "{(tmp_path / "fallback-data").as_posix()}"
""",
        encoding="utf-8",
    )
    fallback = VoiceAssistant(
        load_config(fallback_path),
        recorder=FakeRecorder(),
        recognizer=FakeRecognizer(),
        agent=FakeAgent(),
        speaker=FakeSpeaker(),
    )
    try:
        assert isinstance(fallback.tts, DeepSeekSpeechClient)
    finally:
        fallback.close()
