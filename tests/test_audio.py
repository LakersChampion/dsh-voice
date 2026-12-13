from __future__ import annotations

import io
import threading
import wave

import numpy as np

import dsh_voice.audio as audio_module
from dsh_voice.audio import (
    AudioDevice,
    AudioRecorder,
    StreamingPCM16Resampler,
    pcm16_to_wav,
    recording_from_wav,
    resample_pcm16,
    resolve_device,
)
from dsh_voice.config import AudioConfig


def test_wav_is_mono_pcm16() -> None:
    samples = np.array([0, 100, -100, 32767, -32768], dtype=np.int16)
    payload = pcm16_to_wav(samples, 16_000)
    with wave.open(io.BytesIO(payload), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == 16_000
        assert wav.getnframes() == len(samples)
        assert (
            np.frombuffer(wav.readframes(len(samples)), dtype="<i2").tolist()
            == samples.tolist()
        )


def test_resample_changes_length_and_preserves_amplitude_scale() -> None:
    rate = 8_000
    count = 800
    samples = (np.sin(np.linspace(0, 20, count)) * 10_000).astype(np.int16)
    resampled = resample_pcm16(samples, rate, 16_000)
    assert abs(len(resampled) - 1_600) <= 1
    assert np.max(np.abs(resampled.astype(np.int32))) > 1_000


def test_streaming_resampler_matches_complete_result_on_final_size() -> None:
    samples = (np.sin(np.linspace(0, 50, 2_400)) * 12_000).astype("<i2")
    resampler = StreamingPCM16Resampler(24_000, 8_000)
    pieces = []
    for start in range(0, len(samples), 333):
        pieces.append(resampler.process(samples[start : start + 333].tobytes()))
    pieces.append(resampler.flush())
    output = np.concatenate(pieces)
    assert abs(len(output) - 800) <= 2
    assert np.max(np.abs(output.astype(np.int32))) > 1_000


def test_recording_from_wav_round_trip(tmp_path) -> None:
    samples = (np.sin(np.linspace(0, 20, 800)) * 5_000).astype(np.int16)
    path = tmp_path / "input.wav"
    path.write_bytes(pcm16_to_wav(samples, 8_000))
    recording = recording_from_wav(path)
    assert recording.sample_rate == 8_000
    assert recording.samples.tolist() == samples.tolist()


def test_requested_rate_selects_matching_endpoint(monkeypatch) -> None:
    devices = [
        AudioDevice(1, "aigo T60 stereo", 0, 0, 2, 44_100),
        AudioDevice(2, "aigo T60 hands-free", 3, 0, 1, 8_000),
    ]
    monkeypatch.setattr(audio_module, "list_audio_devices", lambda: devices)

    def supports(device: AudioDevice, _direction: str, _rate: int) -> bool:
        return device.index == 2

    monkeypatch.setattr(audio_module, "_supports_rate", supports)
    selected = resolve_device("aigo T60", "output", 8_000)
    assert selected.index == 2
    assert selected.sample_rate == 8_000


def test_barge_in_vad_starts_capture_and_keeps_utterance_tail(monkeypatch) -> None:
    silence = np.zeros(240, dtype=np.int16)
    speech = (np.sin(np.linspace(0, 240, 240)) * 12_000).astype(np.int16)
    blocks = [silence, silence, *([speech] * 8), *([silence] * 11)]

    class FakeInputStream:
        def __init__(self, **_kwargs):
            self.blocks = iter(blocks)

        def __enter__(self):
            return self

        def __exit__(self, *_exc_info):
            return None

        def read(self, timeout=2.0):
            del timeout
            return next(self.blocks), False

    monkeypatch.setattr(
        audio_module,
        "resolve_device",
        lambda *_args, **_kwargs: audio_module.ResolvedDevice(
            1,
            "fake microphone",
            8_000,
        ),
    )
    monkeypatch.setattr(audio_module, "QueuedInputStream", FakeInputStream)
    recorder = AudioRecorder(
        AudioConfig(
            block_ms=30,
            silence_ms=300,
            min_speech_ms=120,
            max_utterance_seconds=2,
            pre_roll_ms=90,
            barge_in_speech_ms=90,
            barge_in_grace_ms=60,
            barge_in_threshold=0.03,
        )
    )
    active = threading.Event()
    active.set()
    triggered = []

    recording = recorder.listen_for_barge_in(
        active,
        on_speech_start=lambda: triggered.append(True),
    )

    assert triggered == [True]
    assert recording is not None
    assert recording.duration_seconds >= 0.2


def test_utterance_limit_starts_after_speech_not_after_listening(
    monkeypatch,
) -> None:
    silence = np.zeros(240, dtype=np.int16)
    speech = (np.sin(np.linspace(0, 240, 240)) * 12_000).astype(np.int16)
    blocks = [
        *([silence] * 50),
        *([speech] * 10),
        *([silence] * 10),
    ]

    class FakeInputStream:
        def __init__(self, **_kwargs):
            self.blocks = iter(blocks)

        def __enter__(self):
            return self

        def __exit__(self, *_exc_info):
            return None

        def read(self):
            return next(self.blocks), False

    monkeypatch.setattr(
        audio_module,
        "resolve_device",
        lambda *_args, **_kwargs: audio_module.ResolvedDevice(
            1,
            "fake microphone",
            8_000,
        ),
    )
    monkeypatch.setattr(audio_module, "QueuedInputStream", FakeInputStream)
    recorder = AudioRecorder(
        AudioConfig(
            block_ms=30,
            silence_ms=300,
            min_speech_ms=120,
            max_utterance_seconds=1.2,
            pre_roll_ms=90,
        )
    )

    recording = recorder.record()

    assert recording.duration_seconds >= 0.5


def test_record_re_resolves_the_endpoint_for_a_reconnected_headset(monkeypatch) -> None:
    """A Bluetooth reconnect can change the device index; each attempt re-resolves."""

    voiced = np.full(240, 3000, dtype=np.int16)

    class FakeInputStream:
        def __init__(self, **_kwargs):
            self.blocks = iter([voiced] * 200)

        def __enter__(self):
            return self

        def __exit__(self, *_exc_info):
            return None

        def read(self, timeout=2.0):
            del timeout
            return next(self.blocks), False

    calls: list[str] = []

    def fake_resolve(selector, direction, rate=0):
        del selector, rate
        calls.append(direction)
        return audio_module.ResolvedDevice(len(calls), "headset", 8_000)

    monkeypatch.setattr(audio_module, "resolve_device", fake_resolve)
    monkeypatch.setattr(audio_module, "QueuedInputStream", FakeInputStream)
    recorder = AudioRecorder(
        AudioConfig(
            block_ms=30,
            silence_ms=300,
            min_speech_ms=120,
            max_utterance_seconds=2,
            pre_roll_ms=90,
        )
    )
    calls.clear()

    recorder.record()
    recorder.record()

    # __init__ resolves once; every record() call must resolve again.
    assert calls == ["input", "input"]
    assert recorder.device.index == 2
