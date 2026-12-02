from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest

from dsh_voice.audio import Recording
from dsh_voice.config import load_config
from dsh_voice.deepseek import DeepSeekSpeechClient
from dsh_voice.dsh_bridge import DshAgentBridge
from dsh_voice.orchestrator import VoiceAssistant

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_DSH_INTEGRATION") != "1",
    reason="set RUN_DSH_INTEGRATION=1 to run the real DSH process integration",
)


class _MockDeepSeekHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    requests: ClassVar[list[object]] = []
    tool_call_first = False
    tool_name = "home_presence_status"

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        body = self.rfile.read(length)
        if self.path == "/v1/tools/asr":
            assert b"RIFF" in body
            self._json({"text": "integration input"})
            return
        if self.path == "/v1/tools/tts":
            payload = json.loads(body)
            assert payload["format"] == "pcm"
            audio = np.zeros(2_400, dtype="<i2").tobytes()
            self.send_response(200)
            self.send_header("content-type", "application/octet-stream")
            self.send_header("content-length", str(len(audio)))
            self.end_headers()
            self.wfile.write(audio)
            return
        if self.path == "/v1/messages":
            self.requests.append(json.loads(body))
            request_index = len(self.requests) - 1
            if self.tool_call_first and request_index == 0:
                events = [
                    {
                        "type": "message_start",
                        "message": {
                            "id": "msg_tool",
                            "model": "deepseek-flash",
                            "usage": {"input_tokens": 3, "output_tokens": 0},
                        },
                    },
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {
                            "type": "tool_use",
                            "id": "tool_home_presence",
                            "name": self.tool_name,
                            "input": {},
                        },
                    },
                    {"type": "content_block_stop", "index": 0},
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": "tool_use"},
                        "usage": {"output_tokens": 1},
                    },
                    {"type": "message_stop"},
                ]
            else:
                events = [
                    {
                        "type": "message_start",
                        "message": {
                            "id": "msg_integration",
                            "model": "deepseek-flash",
                            "usage": {"input_tokens": 3, "output_tokens": 0},
                        },
                    },
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {"type": "text", "text": ""},
                    },
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": "integration answer"},
                    },
                    {"type": "content_block_stop", "index": 0},
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": "end_turn"},
                        "usage": {"output_tokens": 2},
                    },
                    {"type": "message_stop"},
                ]
            wire = "".join(
                f"data: {json.dumps(event)}\n\n" for event in events
            ).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(wire)))
            self.end_headers()
            self.wfile.write(wire)
            return
        self.send_error(404)

    def _json(self, payload: object) -> None:
        wire = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(wire)))
        self.end_headers()
        self.wfile.write(wire)

    def log_message(self, _format: str, *_args: object) -> None:
        return


class FakeSpeaker:
    def __init__(self) -> None:
        self.bytes = bytearray()

    def play_pcm_stream(self, chunks, *, source_rate: int = 24_000) -> None:
        assert source_rate == 24_000
        for chunk in chunks:
            self.bytes.extend(chunk)


def test_real_dsh_pipeline_with_mock_deepseek(tmp_path: Path) -> None:
    _MockDeepSeekHandler.requests = []
    _MockDeepSeekHandler.tool_call_first = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockDeepSeekHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
base_url = "http://127.0.0.1:{port}"
chat_base_url = "http://127.0.0.1:{port}"
api_key = "test-key"
model = "deepseek-flash"

[dsh]
home = "{(tmp_path / "dsh-home").as_posix()}"
bin = "E:/dsharness/软件/dsh-voice/.runtime/node_modules/.bin/dsh.cmd"
node_dir = "E:/dsharness/软件/.tools/node-v24.22.3-win-x64"
profile = "sdk"
provider = "deepseek-official"
time_zone = "Asia/Shanghai"
patches = [
  "E:/dsharness/软件/dsh-voice/config/dsh-voice.patch.yml",
  "E:/dsharness/软件/dsh-voice/config/memory.patch.yml",
]
memory_file = "{(tmp_path / "memory.jsonl").as_posix()}"

[identity]
user_id = "integration-user"
device_id = "integration-device"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    speech = DeepSeekSpeechClient(config.deepseek)
    agent = DshAgentBridge(config)
    speaker = FakeSpeaker()
    assistant = VoiceAssistant(
        config,
        recorder=None,
        recognizer=speech,
        agent=agent,
        speaker=speaker,
        tts=speech,
    )
    try:
        transcript, response = assistant.handle_recording(
            Recording(
                samples=np.zeros(1_600, dtype=np.int16),
                sample_rate=16_000,
                duration_seconds=0.1,
            )
        )
    finally:
        assistant.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert transcript == "integration input"
    assert response == "integration answer"
    assert len(speaker.bytes) == 4_800
    assert config.sessions_path.is_file()
    assert config.dsh.memory_file is not None
    stored_sessions = [
        path
        for path in config.dsh.home.rglob("*")
        if path.is_file() and "session" in path.name.casefold()
    ]
    assert stored_sessions, "the real DSH runtime did not persist its Session log"


def test_presence_context_and_tools_reach_real_dsh_request(tmp_path: Path) -> None:
    installed_profile = Path("E:/dsharness/软件/dsh-voice/data/dsh-home/profiles/sdk")
    if not (
        installed_profile / "node_modules/@dsh-voice/dsh-presence/package.json"
    ).is_file():
        pytest.skip("presence plugin is not installed in the local DSH profile")
    _MockDeepSeekHandler.requests = []
    _MockDeepSeekHandler.tool_call_first = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockDeepSeekHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
base_url = "http://127.0.0.1:{port}"
chat_base_url = "http://127.0.0.1:{port}"
api_key = "test-key"
model = "deepseek-flash"

[dsh]
home = "{(installed_profile.parent.parent).as_posix()}"
bin = "E:/dsharness/软件/dsh-voice/.runtime/node_modules/.bin/dsh.cmd"
node_dir = "E:/dsharness/软件/.tools/node-v24.22.3-win-x64"
profile = "sdk"
provider = "deepseek-official"
time_zone = "Asia/Shanghai"
patches = [
  "E:/dsharness/软件/dsh-voice/config/dsh-voice.patch.yml",
  "E:/dsharness/软件/dsh-voice/config/memory.patch.yml",
]
memory_file = "{(tmp_path / "memory.jsonl").as_posix()}"

[identity]
user_id = "presence-integration-user"
device_id = "presence-integration-device"

[presence]
phone_mac = "AA:BB:CC:DD:EE:FF"
database_path = "{(tmp_path / "presence.sqlite").as_posix()}"
provider = "windows-neighbor"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    agent = DshAgentBridge(config)
    try:
        response = agent.ask("presence integration")
    finally:
        agent.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert response == "integration answer"
    request_text = json.dumps(_MockDeepSeekHandler.requests, ensure_ascii=False)
    assert "<personal-context:phone-home>" in request_text
    assert "home_presence_status" in request_text


def test_home_presence_tool_executes_inside_real_dsh(tmp_path: Path) -> None:
    installed_profile = Path("E:/dsharness/软件/dsh-voice/data/dsh-home/profiles/sdk")
    if not (
        installed_profile / "node_modules/@dsh-voice/dsh-presence/package.json"
    ).is_file():
        pytest.skip("presence plugin is not installed in the local DSH profile")
    _MockDeepSeekHandler.requests = []
    _MockDeepSeekHandler.tool_call_first = True
    _MockDeepSeekHandler.tool_name = "home_presence_status"
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockDeepSeekHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
base_url = "http://127.0.0.1:{port}"
chat_base_url = "http://127.0.0.1:{port}"
api_key = "test-key"
model = "deepseek-flash"

[dsh]
home = "{(installed_profile.parent.parent).as_posix()}"
bin = "E:/dsharness/软件/dsh-voice/.runtime/node_modules/.bin/dsh.cmd"
node_dir = "E:/dsharness/软件/.tools/node-v24.22.3-win-x64"
profile = "sdk"
provider = "deepseek-official"
time_zone = "Asia/Shanghai"
patches = [
  "E:/dsharness/软件/dsh-voice/config/dsh-voice.patch.yml",
  "E:/dsharness/软件/dsh-voice/config/memory.patch.yml",
]
memory_file = "{(tmp_path / "memory.jsonl").as_posix()}"

[identity]
    user_id = "presence-tool-user"
    device_id = "presence-tool-device"

[presence]
phone_mac = "AA:BB:CC:DD:EE:FF"
database_path = "{(tmp_path / "presence.sqlite").as_posix()}"
provider = "windows-neighbor"

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    agent = DshAgentBridge(config)
    try:
        response = agent.ask("check home presence")
    finally:
        agent.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert response == "integration answer"
    assert len(_MockDeepSeekHandler.requests) == 2
    second_request = json.dumps(
        _MockDeepSeekHandler.requests[1],
        ensure_ascii=False,
    )
    assert "AA:BB:CC:DD:EE:FF" in second_request


def test_memory_sync_status_tool_executes_inside_real_dsh(tmp_path: Path) -> None:
    installed_profile = Path("E:/dsharness/软件/dsh-voice/data/dsh-home/profiles/sdk")
    if not (
        installed_profile / "node_modules/@dsh-voice/dsh-memory-sync/package.json"
    ).is_file():
        pytest.skip("memory sync plugin is not installed in the local DSH profile")
    _MockDeepSeekHandler.requests = []
    _MockDeepSeekHandler.tool_call_first = True
    _MockDeepSeekHandler.tool_name = "memory_sync_status"
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockDeepSeekHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    memory_file = tmp_path / "memory.jsonl"
    memory_file.write_text("", encoding="utf-8")

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
base_url = "http://127.0.0.1:{port}"
chat_base_url = "http://127.0.0.1:{port}"
api_key = "test-key"
model = "deepseek-flash"

[dsh]
home = "{(installed_profile.parent.parent).as_posix()}"
bin = "E:/dsharness/软件/dsh-voice/.runtime/node_modules/.bin/dsh.cmd"
node_dir = "E:/dsharness/软件/.tools/node-v24.22.3-win-x64"
profile = "sdk"
provider = "deepseek-official"
time_zone = "Asia/Shanghai"
patches = [
  "E:/dsharness/软件/dsh-voice/config/dsh-voice.patch.yml",
  "E:/dsharness/软件/dsh-voice/config/memory.patch.yml",
]
memory_file = "{(memory_file).as_posix()}"

[identity]
user_id = "memory-sync-tool-user"
device_id = "memory-sync-tool-device"

[memory_cloud]
url = "http://127.0.0.1:9"
token = "test-token"
namespace = "user-one"
device_id = "device-one"
state_database_path = "{(tmp_path / "sync.sqlite").as_posix()}"
preflight_sync = false

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    agent = DshAgentBridge(config)
    try:
        response = agent.ask("check memory sync")
    finally:
        agent.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert response == "integration answer"
    assert len(_MockDeepSeekHandler.requests) == 2
    second_request = json.dumps(
        _MockDeepSeekHandler.requests[1],
        ensure_ascii=False,
    )
    assert "memory_sync_status" in second_request
    assert "enabled" in second_request


def test_agent_brain_status_tool_executes_inside_real_dsh(tmp_path: Path) -> None:
    installed_profile = Path("E:/dsharness/软件/dsh-voice/data/dsh-home/profiles/sdk")
    if not (
        installed_profile / "node_modules/@dsh-voice/dsh-agent-brain/package.json"
    ).is_file():
        pytest.skip("agent brain plugin is not installed in the local DSH profile")
    _MockDeepSeekHandler.requests = []
    _MockDeepSeekHandler.tool_call_first = True
    _MockDeepSeekHandler.tool_name = "agent_brain_status"
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockDeepSeekHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"""
[deepseek]
base_url = "http://127.0.0.1:{port}"
chat_base_url = "http://127.0.0.1:{port}"
api_key = "test-key"
model = "deepseek-flash"

[dsh]
home = "{(installed_profile.parent.parent).as_posix()}"
bin = "E:/dsharness/软件/dsh-voice/.runtime/node_modules/.bin/dsh.cmd"
node_dir = "E:/dsharness/软件/.tools/node-v24.22.3-win-x64"
profile = "sdk"
provider = "deepseek-official"
time_zone = "Asia/Shanghai"
patches = [
  "E:/dsharness/软件/dsh-voice/config/dsh-voice.patch.yml",
  "E:/dsharness/软件/dsh-voice/config/memory.patch.yml",
]
memory_file = "{(tmp_path / "memory.jsonl").as_posix()}"

[identity]
user_id = "agent-brain-tool-user"
device_id = "agent-brain-tool-device"

[agent_brain]
data_dir = "{(tmp_path / "agent-brain").as_posix()}"
embedding_service_url = "http://127.0.0.1:9"
evolution_enabled = false

[storage]
data_dir = "{(tmp_path / "data").as_posix()}"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    agent = DshAgentBridge(config)
    try:
        response = agent.ask("check agent brain")
    finally:
        agent.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert response == "integration answer"
    assert len(_MockDeepSeekHandler.requests) == 2
    first_request = json.dumps(
        _MockDeepSeekHandler.requests[0],
        ensure_ascii=False,
    )
    second_request = json.dumps(
        _MockDeepSeekHandler.requests[1],
        ensure_ascii=False,
    )
    assert "agent_brain_status" in first_request
    assert "llm_available" in second_request
    assert (tmp_path / "agent-brain" / "MEMORY.md").is_file()
    assert (tmp_path / "agent-brain" / "knowledge" / "index.md").is_file()
