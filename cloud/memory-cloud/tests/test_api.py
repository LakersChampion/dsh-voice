from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient
from memory_cloud.app import create_app
from memory_cloud.settings import Settings


def _app(tmp_path: Path):
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'memory.sqlite').as_posix()}",
        admin_token="admin-secret",
        snapshot_dir=tmp_path / "snapshots",
        host="127.0.0.1",
        port=8090,
    )
    return create_app(settings)


def _device(client: TestClient, label: str) -> tuple[str, str]:
    namespace = client.post(
        "/v1/admin/namespaces",
        headers={"Authorization": "Bearer admin-secret"},
        json={"namespace": "user-one"},
    )
    assert namespace.status_code == 200
    response = client.post(
        "/v1/admin/namespaces/user-one/devices",
        headers={"Authorization": "Bearer admin-secret"},
        json={"label": label},
    )
    assert response.status_code == 200
    payload = response.json()
    return payload["device_id"], payload["token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _document(
    path: str,
    content: str,
    *,
    base: str | None = None,
    deleted: bool = False,
    op_suffix: str = "0001",
) -> dict:
    base_content = "" if base is None else base
    base_hash = (
        hashlib.sha256(base_content.encode("utf-8")).hexdigest()
        if base is not None
        else None
    )
    incoming = "" if deleted else content
    digest = hashlib.sha256(
        f"{path}|{base_hash}|{incoming}|{deleted}".encode()
    ).hexdigest()[:40]
    return {
        "op_id": f"doc-{digest}-{op_suffix}",
        "path": path,
        "base_hash": base_hash,
        "base_content": base_content,
        "content": incoming,
        "deleted": deleted,
    }


def _entity_ops(prefix: str) -> list[dict]:
    return [
        {
            "op_id": f"{prefix}-entity-0001",
            "kind": "entity_upsert",
            "logical_time": 1,
            "payload": {"name": "Alice", "entityType": "person"},
        }
    ]


def _observation_op(prefix: str, observation: str, logical_time: int = 2) -> dict:
    return {
        "op_id": f"{prefix}-obs-0001",
        "kind": "observation_upsert",
        "logical_time": logical_time,
        "payload": {"entityName": "Alice", "observation": observation},
    }


def test_admin_auth_sync_and_snapshot(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path))
    device_id, token = _device(client, "desktop")
    assert device_id

    response = client.post(
        "/v1/namespaces/user-one/sync",
        headers=_headers(token),
        json={
            "base_revision": 0,
            "ops": _entity_ops("desktop") + [_observation_op("desktop", "likes tea")],
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["revision"] == 2
    assert payload["snapshot"]["entities"] == [
        {
            "name": "Alice",
            "entityType": "person",
            "observations": ["likes tea"],
        }
    ]
    assert Path(payload["snapshot_archive"]).is_file()

    snapshot = client.get(
        "/v1/namespaces/user-one/snapshot",
        headers=_headers(token),
    )
    assert snapshot.status_code == 200
    assert snapshot.json()["snapshot_hash"] == payload["snapshot_hash"]
    assert client.get("/v1/namespaces/user-one/snapshot").status_code == 401


def test_duplicate_operations_are_idempotent(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path))
    _, token = _device(client, "desktop")
    body = {
        "base_revision": 0,
        "ops": _entity_ops("desktop") + [_observation_op("desktop", "likes tea")],
    }
    first = client.post(
        "/v1/namespaces/user-one/sync",
        headers=_headers(token),
        json=body,
    ).json()
    second = client.post(
        "/v1/namespaces/user-one/sync",
        headers=_headers(token),
        json=body,
    ).json()
    assert second["revision"] == first["revision"]
    assert second["accepted_ops"] == 0
    assert second["ignored_ops"] == 2


def test_concurrent_devices_merge_without_lost_observations(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path))
    _, token_a = _device(client, "desktop-a")
    _, token_b = _device(client, "desktop-b")

    def upload(token: str, prefix: str, observation: str):
        return client.post(
            "/v1/namespaces/user-one/sync",
            headers=_headers(token),
            json={
                "base_revision": 0,
                "ops": _entity_ops(prefix) + [_observation_op(prefix, observation)],
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(upload, token_a, "device-a", "likes tea")
        second = pool.submit(upload, token_b, "device-b", "likes coffee")
        assert first.result().status_code == 200
        assert second.result().status_code == 200

    snapshot = client.get(
        "/v1/namespaces/user-one/snapshot",
        headers=_headers(token_a),
    ).json()["snapshot"]
    assert snapshot["entities"][0]["observations"] == [
        "likes coffee",
        "likes tea",
    ]


def test_observation_delete_creates_tombstone(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path))
    _, token = _device(client, "desktop")
    client.post(
        "/v1/namespaces/user-one/sync",
        headers=_headers(token),
        json={
            "base_revision": 0,
            "ops": _entity_ops("desktop") + [_observation_op("desktop", "likes tea")],
        },
    )
    response = client.post(
        "/v1/namespaces/user-one/sync",
        headers=_headers(token),
        json={
            "base_revision": 2,
            "ops": [
                {
                    "op_id": "desktop-delete-0001",
                    "kind": "observation_delete",
                    "logical_time": 3,
                    "payload": {
                        "entityName": "Alice",
                        "observation": "likes tea",
                    },
                }
            ],
        },
    )
    assert response.status_code == 200
    assert response.json()["snapshot"]["entities"][0]["observations"] == []


def test_invalid_operation_does_not_partially_apply(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path))
    _, token = _device(client, "desktop")
    response = client.post(
        "/v1/namespaces/user-one/sync",
        headers=_headers(token),
        json={
            "base_revision": 0,
            "ops": [
                _entity_ops("desktop")[0],
                {
                    "op_id": "bad-observation-1",
                    "kind": "observation_upsert",
                    "logical_time": 2,
                    "payload": {"entityName": "Alice", "observation": ""},
                },
            ],
        },
    )
    assert response.status_code == 422
    snapshot = client.get(
        "/v1/namespaces/user-one/snapshot",
        headers=_headers(token),
    ).json()
    assert snapshot["revision"] == 0
    assert snapshot["snapshot"] == {"entities": [], "relations": []}


def test_wrong_namespace_token_is_rejected(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path))
    _, token = _device(client, "desktop")
    client.post(
        "/v1/admin/namespaces",
        headers={"Authorization": "Bearer admin-secret"},
        json={"namespace": "user-two"},
    )
    response = client.post(
        "/v1/namespaces/user-two/sync",
        headers=_headers(token),
        json={"base_revision": 0, "ops": []},
    )
    assert response.status_code == 401


def test_token_can_access_owner_child_namespace(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path))
    _, token = _device(client, "desktop")
    child = "user-one:spk-speaker-a"

    response = client.post(
        f"/v1/namespaces/{child}/sync",
        headers=_headers(token),
        json={"base_revision": 0, "ops": []},
    )

    assert response.status_code == 200
    snapshot = client.get(
        f"/v1/namespaces/{child}/snapshot",
        headers=_headers(token),
    )
    assert snapshot.status_code == 200
    assert snapshot.json()["revision"] == 0


def test_document_sync_merges_independent_edits_without_losing_lines(
    tmp_path: Path,
) -> None:
    client = TestClient(_app(tmp_path))
    _, token_a = _device(client, "desktop-a")
    _, token_b = _device(client, "desktop-b")
    base = "# Memory\n\n- likes tea\n- lives in Shenzhen\n- uses DSH\n"
    created = client.post(
        "/v1/namespaces/user-one/documents/sync",
        headers=_headers(token_a),
        json={
            "base_revision": 0,
            "documents": [_document("MEMORY.md", base)],
        },
    )
    assert created.status_code == 200, created.text

    edited_a = base.replace("likes tea", "likes jasmine tea")
    edited_b = base.replace("uses DSH", "uses DSH and Pipecat")
    response_a = client.post(
        "/v1/namespaces/user-one/documents/sync",
        headers=_headers(token_a),
        json={
            "base_revision": created.json()["revision"],
            "documents": [_document("MEMORY.md", edited_a, base=base)],
        },
    )
    assert response_a.status_code == 200, response_a.text
    response_b = client.post(
        "/v1/namespaces/user-one/documents/sync",
        headers=_headers(token_b),
        json={
            "base_revision": created.json()["revision"],
            "documents": [_document("MEMORY.md", edited_b, base=base)],
        },
    )
    assert response_b.status_code == 200, response_b.text
    payload = response_b.json()
    content = payload["documents"][0]["content"]
    assert "likes jasmine tea" in content
    assert "uses DSH and Pipecat" in content
    assert payload["conflict_documents"] == 0


def test_document_sync_preserves_conflicting_edits_with_markers(
    tmp_path: Path,
) -> None:
    client = TestClient(_app(tmp_path))
    _, token_a = _device(client, "desktop-a")
    _, token_b = _device(client, "desktop-b")
    base = "# Memory\n\n- favorite drink: tea\n"
    client.post(
        "/v1/namespaces/user-one/documents/sync",
        headers=_headers(token_a),
        json={"documents": [_document("MEMORY.md", base)]},
    )
    first = client.post(
        "/v1/namespaces/user-one/documents/sync",
        headers=_headers(token_a),
        json={
            "documents": [
                _document(
                    "MEMORY.md",
                    base.replace("tea", "coffee"),
                    base=base,
                )
            ]
        },
    )
    assert first.status_code == 200, first.text
    second = client.post(
        "/v1/namespaces/user-one/documents/sync",
        headers=_headers(token_b),
        json={
            "documents": [
                _document(
                    "MEMORY.md",
                    base.replace("tea", "oolong"),
                    base=base,
                )
            ]
        },
    )
    assert second.status_code == 200, second.text
    payload = second.json()
    assert payload["conflict_documents"] == 1
    content = payload["documents"][0]["content"]
    assert "<<<<<<< cloud" in content
    assert "favorite drink: coffee" in content
    assert "favorite drink: oolong" in content
    assert ">>>>>>> local" in content
