from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from memory_cloud.app import create_app
from memory_cloud.settings import Settings

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_CLOUD_INTEGRATION") != "1",
    reason="set RUN_CLOUD_INTEGRATION=1 to run cloud-to-plugin integration",
)

ROOT = Path("E:/dsharness/软件/dsh-voice")
NODE = Path("E:/dsharness/软件/.tools/node-v24.22.3-win-x64/node.exe")
CLI = ROOT / "plugins/dsh-memory-sync/bin/sync.js"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _create_device(base_url: str, label: str) -> str:
    headers = {"Authorization": "Bearer admin-secret"}
    namespace = httpx.post(
        f"{base_url}/v1/admin/namespaces",
        headers=headers,
        json={"namespace": "user-one"},
    )
    assert namespace.status_code == 200, namespace.text
    device = httpx.post(
        f"{base_url}/v1/admin/namespaces/user-one/devices",
        headers=headers,
        json={"label": label},
    )
    assert device.status_code == 200, device.text
    return device.json()["token"]


def _write_memory(path: Path, name: str, observation: str) -> None:
    path.write_text(
        json.dumps(
            {
                "type": "entity",
                "name": name,
                "entityType": "person",
                "observations": [observation],
            }
        )
        + "\n",
        encoding="utf-8",
    )


def _sync(
    memory_file: Path,
    state_db: Path,
    base_url: str,
    token: str,
    device_id: str,
    agent_brain_dir: Path | None = None,
) -> dict:
    env = {
        **os.environ,
        "DSH_MEMORY_FILE_PATH": str(memory_file),
        "DSH_MEMORY_CLOUD_URL": base_url,
        "DSH_MEMORY_CLOUD_TOKEN": token,
        "DSH_MEMORY_CLOUD_NAMESPACE": "user-one",
        "DSH_MEMORY_SYNC_DEVICE_ID": device_id,
        "DSH_MEMORY_SYNC_STATE_DB": str(state_db),
        "DSH_MEMORY_SYNC_IDLE_MINUTES": "5",
        "DSH_MEMORY_SYNC_POLL_SECONDS": "30",
        "DSH_MEMORY_SYNC_TIMEOUT_SECONDS": "10",
        "DSH_MEMORY_SYNC_MIN_OBSERVATION_CHARS": "4",
    }
    if agent_brain_dir is not None:
        env["DSH_AGENT_BRAIN_DIR"] = str(agent_brain_dir)
    result = subprocess.run(
        [str(NODE), str(CLI), "--once", "--apply"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_two_devices_merge_and_pull_shared_memory(tmp_path: Path) -> None:
    port = _free_port()
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'cloud.sqlite').as_posix()}",
        admin_token="admin-secret",
        snapshot_dir=tmp_path / "snapshots",
        host="127.0.0.1",
        port=port,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="127.0.0.1",
            port=port,
            log_level="error",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{base_url}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise AssertionError("memory cloud did not start")

        token_a = _create_device(base_url, "home-pc")
        token_b = _create_device(base_url, "phone")
        memory_a = tmp_path / "memory-a.jsonl"
        memory_b = tmp_path / "memory-b.jsonl"
        _write_memory(memory_a, "Alice", "likes tea")
        _write_memory(memory_b, "Bob", "likes coffee")

        result_a = _sync(
            memory_a,
            tmp_path / "state-a.sqlite",
            base_url,
            token_a,
            "home-pc",
        )
        assert result_a["revision"] == 2
        result_b = _sync(
            memory_b,
            tmp_path / "state-b.sqlite",
            base_url,
            token_b,
            "phone",
        )
        assert result_b["revision"] == 4

        final_a = _sync(
            memory_a,
            tmp_path / "state-a.sqlite",
            base_url,
            token_a,
            "home-pc",
        )
        assert final_a["revision"] == 4
        snapshot = httpx.get(
            f"{base_url}/v1/namespaces/user-one/snapshot",
            headers={"Authorization": f"Bearer {token_a}"},
        ).json()["snapshot"]
        assert [entity["name"] for entity in snapshot["entities"]] == ["Alice", "Bob"]
        text_a = memory_a.read_text(encoding="utf-8")
        text_b = memory_b.read_text(encoding="utf-8")
        assert "Alice" in text_a and "Bob" in text_a
        assert "Alice" in text_b and "Bob" in text_b
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_two_devices_merge_agent_brain_markdown(tmp_path: Path) -> None:
    port = _free_port()
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'documents-cloud.sqlite').as_posix()}",
        admin_token="admin-secret",
        snapshot_dir=tmp_path / "documents-snapshots",
        host="127.0.0.1",
        port=port,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="127.0.0.1",
            port=port,
            log_level="error",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{base_url}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise AssertionError("memory cloud did not start")

        token_a = _create_device(base_url, "home-pc")
        token_b = _create_device(base_url, "phone")
        brain_a = tmp_path / "brain-a"
        brain_b = tmp_path / "brain-b"
        brain_a.mkdir()
        brain_b.mkdir()
        memory_a = brain_a / "MEMORY.md"
        memory_b = brain_b / "MEMORY.md"
        memory_a.write_text(
            "# Memory\n\n- likes tea\n- lives in Shenzhen\n- uses DSH\n",
            encoding="utf-8",
        )

        _sync(
            tmp_path / "graph-a.jsonl",
            tmp_path / "state-a.sqlite",
            base_url,
            token_a,
            "home-pc",
            brain_a,
        )
        _sync(
            tmp_path / "graph-b.jsonl",
            tmp_path / "state-b.sqlite",
            base_url,
            token_b,
            "phone",
            brain_b,
        )
        assert memory_b.read_text(encoding="utf-8") == memory_a.read_text(
            encoding="utf-8"
        )

        memory_a.write_text(
            memory_a.read_text(encoding="utf-8").replace(
                "likes tea",
                "likes jasmine tea",
            ),
            encoding="utf-8",
        )
        memory_b.write_text(
            memory_b.read_text(encoding="utf-8").replace(
                "uses DSH",
                "uses DSH and Pipecat",
            ),
            encoding="utf-8",
        )
        _sync(
            tmp_path / "graph-a.jsonl",
            tmp_path / "state-a.sqlite",
            base_url,
            token_a,
            "home-pc",
            brain_a,
        )
        _sync(
            tmp_path / "graph-b.jsonl",
            tmp_path / "state-b.sqlite",
            base_url,
            token_b,
            "phone",
            brain_b,
        )
        _sync(
            tmp_path / "graph-a.jsonl",
            tmp_path / "state-a.sqlite",
            base_url,
            token_a,
            "home-pc",
            brain_a,
        )

        merged_a = memory_a.read_text(encoding="utf-8")
        merged_b = memory_b.read_text(encoding="utf-8")
        assert "likes jasmine tea" in merged_a
        assert "uses DSH and Pipecat" in merged_a
        assert "likes jasmine tea" in merged_b
        assert "uses DSH and Pipecat" in merged_b
    finally:
        server.should_exit = True
        thread.join(timeout=10)
