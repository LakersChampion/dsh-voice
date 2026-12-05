from __future__ import annotations

import io
import wave

import numpy as np
from fastapi.testclient import TestClient

from services.esp32_gateway import GatewaySettings, create_app


class FakeAssistant:
    def process(self, wav_bytes: bytes, *, device_id: str):
        assert wav_bytes.startswith(b"RIFF")
        return {
            "device_id": device_id,
            "transcript": "打开灯",
            "response": "好的",
            "audio_pcm_b64": "",
            "speaker_id": "spk-test",
        }

    def close(self):
        return None


def wav_bytes() -> bytes:
    samples = np.zeros(1_600, dtype="<i2").tobytes()
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(samples)
    return output.getvalue()


def test_esp32_gateway_requires_token_and_accepts_wav(tmp_path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(
        f"""
[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    app = create_app(
        config_path=config,
        settings=GatewaySettings(token="secret"),
        assistant_factory=lambda _config: FakeAssistant(),
    )
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.post(
            "/v1/utterance",
            content=wav_bytes(),
            headers={"content-type": "audio/wav"},
        ).status_code == 401
        response = client.post(
            "/v1/utterance",
            content=wav_bytes(),
            headers={
                "authorization": "Bearer secret",
                "x-device-id": "esp32-test",
                "content-type": "audio/wav",
            },
        )
    assert response.status_code == 200
    assert response.json()["device_id"] == "esp32-test"
    assert response.json()["speaker_id"] == "spk-test"
