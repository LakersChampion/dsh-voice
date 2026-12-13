from __future__ import annotations

import json
import sqlite3
import struct
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from dsh_voice.audio import Recording
from dsh_voice.speech_input import SpeechObservation
from dsh_voice.turn_detection import TurnPrediction
from dsh_voice.xiaozhi_codec import (
    OpusFrameDecoder,
    OpusFrameEncoder,
    XiaozhiAutoEndpointBuffer,
    opus_available,
    pack_binary_frame,
    unpack_binary_frame,
)
from dsh_voice.xiaozhi_emotions import infer_xiaozhi_emotion
from services.esp32_gateway import GatewaySettings, StreamingTurnPlan, create_app


def _write_test_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"""
[dsh]
home = "{(tmp_path / "dsh").as_posix()}"
bin = "{(tmp_path / "dsh.cmd").as_posix()}"

[identity_fusion]
enabled = true
database_path = "{(tmp_path / "data/identity/identity.sqlite").as_posix()}"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    return cfg


class StreamingFakeAssistant:
    def __init__(self) -> None:
        self.turn_detector = None
        self.seen_labels: list[str | None] = []

    def prepare_streaming_turn(
        self,
        recording: Recording,
        *,
        device_id: str,
        device_label: str | None = None,
        on_stt: Any | None = None,
    ) -> StreamingTurnPlan:
        self.seen_labels.append(device_label)
        obs = SpeechObservation(
            text="今天火锅太好吃了",
            provider="sensevoice",
            language="zh",
            emotion="happy",
            events=("laughter",),
            speaker_id="spk-owner",
            speaker_similarity=0.91,
        )
        if on_stt is not None:
            on_stt(obs.text, obs)
        reply = "哈哈，火锅确实超级美味！祝你吃得开心。"
        emo = infer_xiaozhi_emotion(
            reply,
            user_emotion=obs.emotion,
            audio_events=obs.events,
        )
        tone = (np.sin(np.linspace(0, 40, 2880)) * 6000).astype("<i2").tobytes()
        segments = iter(
            [
                ("哈哈，火锅确实超级美味！", [tone[:1440], tone[1440:2880]]),
                ("祝你吃得开心。", [tone[:2880]]),
            ]
        )
        return StreamingTurnPlan(
            transcript=obs.text,
            response=reply,
            speaker_id=obs.speaker_id,
            observation=obs,
            emotion=emo,
            tts_segments=segments,
        )

    def prepare_text_turn(
        self,
        text: str,
        *,
        device_id: str,
        device_label: str | None = None,
    ) -> StreamingTurnPlan:
        reply = f"收到指令：{text}，已经搞定！"
        tone = np.zeros(2880, dtype="<i2").tobytes()
        return StreamingTurnPlan(
            transcript=text,
            response=reply,
            speaker_id="spk-sim",
            observation=SpeechObservation.from_text(text),
            emotion=infer_xiaozhi_emotion(reply),
            tts_segments=iter([(reply, [tone])]),
        )

    def synthesize_pcm(self, text: str) -> bytes:
        return np.ones(2880, dtype="<i2").tobytes()

    def close(self) -> None:
        return None


def test_binary_protocol_v1_v2_v3_network_byte_order() -> None:
    raw = b"\x01\x02\x03\x04opus"
    assert pack_binary_frame(raw, version=1) == raw
    f1 = unpack_binary_frame(raw, version=1)
    assert f1.version == 1 and f1.payload == raw and f1.payload_type == "audio"

    packed_v2 = pack_binary_frame(raw, version=2, payload_type="audio", timestamp_ms=123456)
    assert len(packed_v2) == 16 + len(raw)
    ver, msg_type, reserved, ts, size = struct.unpack("!HHIII", packed_v2[:16])
    assert (ver, msg_type, reserved, ts, size) == (2, 0, 0, 123456, len(raw))
    f2 = unpack_binary_frame(packed_v2, version=2)
    assert f2.payload == raw and f2.timestamp_ms == 123456

    json_bytes = b'{"type":"abort"}'
    packed_v3 = pack_binary_frame(json_bytes, version=3, payload_type="json")
    assert len(packed_v3) == 4 + len(json_bytes)
    f3 = unpack_binary_frame(packed_v3, version=3)
    assert f3.version == 3 and f3.payload_type == "json" and f3.payload == json_bytes


def test_xiaozhi_21_emotion_empathy_mapping() -> None:
    assert infer_xiaozhi_emotion("今晚吃顿美味的火锅吧").emotion == "delicious"
    assert infer_xiaozhi_emotion("时间不早啦，晚安好梦").emotion == "sleepy"
    assert infer_xiaozhi_emotion("已经全部搞定！").emotion == "confident"
    # Crying/sad user voice overrides cheerful keywords with gentle loving empathy.
    comfort = infer_xiaozhi_emotion(
        "我一直陪着你，慢慢来",
        user_emotion="sad",
        audio_events=("crying",),
    )
    assert comfort.emotion == "loving"


def test_auto_endpoint_buffer_with_smart_turn() -> None:
    class FakeTurnDetector:
        class config:
            probe_after_ms = 120
            complete_after_silence_ms = 180
            check_interval_ms = 60

        def __init__(self) -> None:
            self.calls = 0

        def threshold(self) -> float:
            return 0.6

        def max_wait_ms(self) -> int:
            return 2000

        def predict(self, samples: np.ndarray, sample_rate: int) -> TurnPrediction:
            self.calls += 1
            prob = 0.25 if self.calls == 1 else 0.88
            return TurnPrediction(complete=prob >= 0.6, probability=prob, model="smart-turn-test")

    detector = FakeTurnDetector()
    buf = XiaozhiAutoEndpointBuffer(
        sample_rate=16_000,
        vad_threshold=0.02,
        min_speech_ms=120,
        silence_ms=900,
        pre_roll_ms=120,
        turn_detector=detector,
    )
    silence = np.zeros(960, dtype="<i2")  # 60ms @ 16kHz
    voiced = np.full(960, 4000, dtype="<i2")  # RMS ~ 0.122

    assert buf.push_samples(silence) is None
    for _ in range(4):  # 240ms speech
        assert buf.push_samples(voiced) is None
    # First 2 silence frames (120ms): Smart Turn returns 0.25 -> keeps waiting!
    assert buf.push_samples(silence) is None
    assert buf.push_samples(silence) is None
    # 3rd silence frame (180ms): Smart Turn returns 0.88 >= 0.6 -> completes early (<900ms)!
    rec = buf.push_samples(silence)
    assert rec is not None
    assert rec.endpoint_probability == pytest.approx(0.88)
    assert rec.duration_seconds >= 0.42


@pytest.mark.skipif(not opus_available(), reason="libopus runtime not installed on this OS")
def test_native_libopus_round_trip() -> None:
    enc = OpusFrameEncoder(sample_rate=16_000, channels=1, frame_duration_ms=60)
    dec = OpusFrameDecoder(sample_rate=16_000, channels=1)
    try:
        t = np.linspace(0, 0.06, 960, endpoint=False)
        sine = (np.sin(2 * np.pi * 440 * t) * 12000).astype("<i2")
        packet = enc.encode_frame(sine.tobytes())
        assert 10 < len(packet) < 600
        decoded = dec.decode_frame(packet)
        assert decoded.size == 960
    finally:
        enc.close()
        dec.close()


def test_xiaozhi_ota_6_digit_pairing_and_identity_fusion(tmp_path: Path) -> None:
    cfg = _write_test_config(tmp_path)
    app = create_app(
        config_path=cfg,
        settings=GatewaySettings(token="secret-tok", pairing_mode="code"),
        assistant_factory=lambda _c: StreamingFakeAssistant(),
    )
    headers = {
        "Device-Id": "AA-BB-CC-11-22-33",
        "Client-Id": "11111111-2222-4333-8444-555555555555",
        "User-Agent": "lichuang-s3/2.5.4",
    }
    with TestClient(app) as client:
        ota1 = client.post(
            "/xiaozhi/ota/",
            headers=headers,
            json={
                "version": 2,
                "mac_address": "aa:bb:cc:11:22:33",
                "chip_model_name": "esp32s3",
                "application": {"version": "2.5.4"},
                "board": {"type": "lichuang-s3", "ssid": "HomeWiFi", "rssi": -49},
                "protocol": {"features": {"mcp": True, "mcp_20260728": True}},
            },
        )
        assert ota1.status_code == 200
        body1 = ota1.json()
        assert "mqtt" not in body1  # Must omit mqtt so firmware chooses WebSocket!
        assert body1["websocket"]["url"].endswith("/xiaozhi/v1/")
        assert body1["websocket"]["token"] == "secret-tok"
        code = body1["activation"]["code"]
        assert len(code) == 6 and code.isdigit()

        # Pending activation returns HTTP 202.
        act_pending = client.post("/xiaozhi/ota/activate", headers=headers, json={})
        assert act_pending.status_code == 202

        # Unapproved WebSocket receives pairing alert.
        with client.websocket_connect(
            "/xiaozhi/v1/",
            headers={"Authorization": "Bearer secret-tok", "Device-Id": "aa:bb:cc:11:22:33"},
        ) as ws:
            ws.send_text(
                json.dumps(
                    {
                        "type": "hello",
                        "version": 1,
                        "transport": "websocket",
                        "audio_params": {"format": "pcm", "sample_rate": 16000},
                    }
                )
            )
            alert = json.loads(ws.receive_text())
            assert alert["type"] == "alert"
            assert code in alert["message"]

        # Approve using the 6-digit code and label room.
        approve = client.post(
            "/v1/xiaozhi/approve",
            headers={"Authorization": "Bearer secret-tok"},
            json={"identifier": code, "label": "立创实战派", "room": "书房"},
        )
        assert approve.status_code == 200
        assert approve.json()["device"]["approved"] is True
        assert approve.json()["device"]["room"] == "书房"

        # Now activate returns 200 and OTA omits activation!
        act_ok = client.post("/xiaozhi/ota/activate", headers=headers, json={})
        assert act_ok.status_code == 200
        ota2 = client.post("/xiaozhi/ota/", headers=headers, json={})
        assert "activation" not in ota2.json()

    # Verify Identity Fusion SQLite received the Xiaozhi device telemetry!
    id_db = sqlite3.connect(tmp_path / "data/identity/identity.sqlite")
    rows = id_db.execute("SELECT device_id, mac FROM devices").fetchall()
    id_db.close()
    assert any("aabbcc112233" in r[0] for r in rows)


def test_xiaozhi_websocket_streaming_mcp_and_camera_vision(tmp_path: Path) -> None:
    cfg = _write_test_config(tmp_path)
    fake_assistant = StreamingFakeAssistant()
    app = create_app(
        config_path=cfg,
        settings=GatewaySettings(token="secret-tok", pairing_mode="auto", frame_pacing_ms=0),
        assistant_factory=lambda _c: fake_assistant,
    )
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    with TestClient(app) as client:
        # 1. Test Camera Multipart Vision Explain endpoint directly (zero python-multipart!).
        vision_res = client.post(
            "/xiaozhi/vision/explain",
            headers={
                "Authorization": "Bearer secret-tok",
                "Device-Id": "02:00:00:00:00:99",
            },
            files={"file": ("snap.png", png_1x1, "image/png")},
            data={"question": "桌子上有什么？"},
        )
        assert vision_res.status_code == 200
        vdata = vision_res.json()
        assert vdata["success"] is True
        assert vdata["dimensions"] == [1, 1]

        # 2. Test Simulator HTML page renders.
        sim_page = client.get("/xiaozhi/simulator")
        assert sim_page.status_code == 200
        assert "小智 AI 虚拟硬件" in sim_page.text

        # 3. Connect simulated Xiaozhi device over /xiaozhi/v1/ with BinaryProtocol v2 + Legacy MCP fallback!
        with client.websocket_connect(
            "/xiaozhi/v1/?token=secret-tok&device-id=02:00:00:00:00:99",
        ) as ws:
            ws.send_text(
                json.dumps(
                    {
                        "type": "hello",
                        "version": 2,
                        "transport": "websocket",
                        "features": {"mcp": True},
                        "audio_params": {
                            "format": "pcm",
                            "sample_rate": 16000,
                            "channels": 1,
                            "frame_duration": 60,
                        },
                    }
                )
            )
            hello_ack = json.loads(ws.receive_text())
            assert hello_ack["type"] == "hello"
            assert hello_ack["transport"] == "websocket"
            session_id = hello_ack["session_id"]

            # Gateway initiates MCP `server/discover` (id=10000); simulate legacy firmware returning -32601!
            discover_msg = json.loads(ws.receive_text())
            assert discover_msg["type"] == "mcp"
            assert discover_msg["payload"]["method"] == "server/discover"
            ws.send_text(
                json.dumps(
                    {
                        "session_id": session_id,
                        "type": "mcp",
                        "payload": {
                            "jsonrpc": "2.0",
                            "id": discover_msg["payload"]["id"],
                            "error": {"code": -32601, "message": "Method not found"},
                        },
                    }
                )
            )

            # Gateway falls back to legacy 2024-11-05 `initialize` with vision capability!
            init_msg = json.loads(ws.receive_text())
            assert init_msg["payload"]["method"] == "initialize"
            assert init_msg["payload"]["params"]["capabilities"]["vision"]["url"].endswith(
                "/xiaozhi/vision/explain"
            )
            ws.send_text(
                json.dumps(
                    {
                        "session_id": session_id,
                        "type": "mcp",
                        "payload": {
                            "jsonrpc": "2.0",
                            "id": init_msg["payload"]["id"],
                            "result": {
                                "protocolVersion": "2024-11-05",
                                "capabilities": {"tools": {}},
                                "serverInfo": {"name": "esp32-s3-box", "version": "2.5.2"},
                            },
                        },
                    }
                )
            )

            notif_msg = json.loads(ws.receive_text())
            assert notif_msg["payload"]["method"] == "notifications/initialized"

            list_msg = json.loads(ws.receive_text())
            assert list_msg["payload"]["method"] == "tools/list"
            ws.send_text(
                json.dumps(
                    {
                        "session_id": session_id,
                        "type": "mcp",
                        "payload": {
                            "jsonrpc": "2.0",
                            "id": list_msg["payload"]["id"],
                            "result": {
                                "tools": [
                                    {
                                        "name": "self.audio_speaker.set_volume",
                                        "description": "Set speaker volume",
                                        "inputSchema": {"type": "object"},
                                    }
                                ]
                            },
                        },
                    }
                )
            )

            # Give warmup 50ms to persist discovered tools, then verify `/v1/xiaozhi/devices`.
            time.sleep(0.05)
            fleet = client.get("/v1/xiaozhi/devices").json()
            assert fleet["online_count"] == 1
            assert fleet["devices"][0]["tools"][0]["name"] == "self.audio_speaker.set_volume"

            # Invoke hardware MCP tool from REST bridge while device responds on WebSocket!
            call_result_holder: dict[str, Any] = {}

            def invoke_mcp_rest() -> None:
                res = client.post(
                    "/v1/xiaozhi/devices/02:00:00:00:00:99/mcp/call",
                    headers={"Authorization": "Bearer secret-tok"},
                    json={"name": "self.audio_speaker.set_volume", "arguments": {"volume": 65}},
                )
                call_result_holder["status"] = res.status_code
                call_result_holder["json"] = res.json()

            caller = threading.Thread(target=invoke_mcp_rest)
            caller.start()
            tool_req = json.loads(ws.receive_text())
            assert tool_req["type"] == "mcp"
            assert tool_req["payload"]["method"] == "tools/call"
            assert tool_req["payload"]["params"]["arguments"] == {"volume": 65}
            ws.send_text(
                json.dumps(
                    {
                        "session_id": session_id,
                        "type": "mcp",
                        "payload": {
                            "jsonrpc": "2.0",
                            "id": tool_req["payload"]["id"],
                            "result": {
                                "content": [{"type": "text", "text": '{"ok":true,"volume":65}'}],
                                "isError": False,
                            },
                        },
                    }
                )
            )
            caller.join(timeout=5)
            assert call_result_holder["status"] == 200
            assert call_result_holder["json"]["ok"] is True

            # 4. Stream a manual press-to-talk voice utterance (BinaryProtocol v2 frames) & verify full downlink!
            ws.send_text(
                json.dumps(
                    {
                        "session_id": session_id,
                        "type": "listen",
                        "state": "start",
                        "mode": "manual",
                    }
                )
            )
            pcm_uplink = np.full(960, 2000, dtype="<i2").tobytes()
            ws.send_bytes(pack_binary_frame(pcm_uplink, version=2, timestamp_ms=60))
            ws.send_text(json.dumps({"session_id": session_id, "type": "listen", "state": "stop"}))

            events: list[dict[str, Any]] = []
            audio_frames: list[bytes] = []
            while True:
                msg = ws.receive()
                if msg.get("text"):
                    parsed = json.loads(msg["text"])
                    events.append(parsed)
                    if parsed.get("type") == "tts" and parsed.get("state") == "stop":
                        break
                elif msg.get("bytes"):
                    unpacked = unpack_binary_frame(msg["bytes"], version=2)
                    audio_frames.append(unpacked.payload)

            types = [(e.get("type"), e.get("state") or e.get("emotion")) for e in events]
            assert ("llm", "thinking") in types
            assert any(e.get("type") == "stt" and "火锅" in e.get("text", "") for e in events)
            assert ("llm", "delicious") in types
            assert ("tts", "start") in types
            sentences = [
                e.get("text")
                for e in events
                if e.get("type") == "tts" and e.get("state") == "sentence_start"
            ]
            assert len(sentences) == 2
            assert len(audio_frames) >= 2


@pytest.mark.skipif(not opus_available(), reason="libopus runtime not installed on this OS")
def test_xiaozhi_websocket_real_opus_end_to_end(tmp_path: Path) -> None:
    cfg = _write_test_config(tmp_path)
    app = create_app(
        config_path=cfg,
        settings=GatewaySettings(token="opus-tok", pairing_mode="auto", frame_pacing_ms=0),
        assistant_factory=lambda _c: StreamingFakeAssistant(),
    )
    enc = OpusFrameEncoder(sample_rate=16_000, channels=1, frame_duration_ms=60)
    dec = OpusFrameDecoder(sample_rate=24_000, channels=1)
    try:
        with TestClient(app) as client, client.websocket_connect(
            "/xiaozhi/v1/",
            headers={"Authorization": "Bearer opus-tok", "Device-Id": "02:aa:bb:cc:dd:ee"},
        ) as ws:
            ws.send_text(
                json.dumps(
                    {
                        "type": "hello",
                        "version": 1,
                        "transport": "websocket",
                        "features": {"mcp": False},
                        "audio_params": {
                            "format": "opus",
                            "sample_rate": 16000,
                            "channels": 1,
                            "frame_duration": 60,
                        },
                    }
                )
            )
            hello = json.loads(ws.receive_text())
            assert hello["audio_params"]["format"] == "opus"
            assert hello["audio_params"]["sample_rate"] == 24000
            sid = hello["session_id"]

            ws.send_text(
                json.dumps({"session_id": sid, "type": "listen", "state": "start", "mode": "manual"})
            )
            t = np.linspace(0, 0.06, 960, endpoint=False)
            sine16k = (np.sin(2 * np.pi * 320 * t) * 8000).astype("<i2")
            ws.send_bytes(enc.encode_frame(sine16k.tobytes()))
            ws.send_text(json.dumps({"session_id": sid, "type": "listen", "state": "stop"}))

            decoded_24k_samples = 0
            while True:
                msg = ws.receive()
                if msg.get("text"):
                    parsed = json.loads(msg["text"])
                    if parsed.get("type") == "tts" and parsed.get("state") == "stop":
                        break
                elif msg.get("bytes"):
                    pcm_out = dec.decode_frame(msg["bytes"])
                    decoded_24k_samples += pcm_out.size
            assert decoded_24k_samples >= 2880
    finally:
        enc.close()
        dec.close()
