"""Concurrency-safe operation merge and deterministic graph snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import (
    EntityState,
    Namespace,
    ObservationState,
    Operation,
    RelationState,
)
from .schemas import OperationInput

_WRITE_LOCK = threading.Lock()
_OP_ID = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


class MemoryOperationError(ValueError):
    """One submitted operation failed validation."""

    def __init__(self, op_id: str, message: str):
        super().__init__(f"{op_id}: {message}")
        self.op_id = op_id


class NamespaceNotFoundError(LookupError):
    """The authenticated namespace does not exist."""


def namespace_write_lock(db: Session):
    """Serialize SQLite writes while leaving PostgreSQL row locks authoritative."""

    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    return _WRITE_LOCK if dialect == "sqlite" else nullcontext()


def validate_operations(ops: list[OperationInput]) -> list[OperationInput]:
    """Validate every operation before a transaction applies any of them."""

    seen: set[str] = set()
    for op in ops:
        if not _OP_ID.fullmatch(op.op_id):
            raise MemoryOperationError(op.op_id, "invalid op_id")
        if op.op_id in seen:
            raise MemoryOperationError(op.op_id, "duplicate op_id in request")
        seen.add(op.op_id)
        _validate_payload(op)
    return ops


def _validate_payload(op: OperationInput) -> None:
    payload = op.payload
    if op.kind == "entity_upsert":
        _required_text(payload, "name", op.op_id)
        _required_text(payload, "entityType", op.op_id)
    elif op.kind == "entity_delete":
        _required_text(payload, "name", op.op_id)
    elif op.kind in {"observation_upsert", "observation_delete"}:
        _required_text(payload, "entityName", op.op_id)
        _required_text(payload, "observation", op.op_id)
    elif op.kind in {"relation_upsert", "relation_delete"}:
        _required_text(payload, "from", op.op_id)
        _required_text(payload, "to", op.op_id)
        _required_text(payload, "relationType", op.op_id)


def _required_text(payload: dict[str, Any], key: str, op_id: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise MemoryOperationError(op_id, f"{key} must be a non-empty string")
    if len(value) > 20_000:
        raise MemoryOperationError(op_id, f"{key} is too long")
    return value.strip()


def apply_sync(
    db: Session,
    *,
    namespace_id: str,
    device_id: str,
    base_revision: int,
    ops: list[OperationInput],
    snapshot_dir: Path | None,
) -> dict[str, Any]:
    """Merge operations under one namespace lock and return the merged snapshot."""

    validate_operations(ops)
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    with namespace_write_lock(db):
        try:
            statement = select(Namespace).where(Namespace.id == namespace_id)
            if dialect != "sqlite":
                statement = statement.with_for_update()
            namespace = db.scalar(statement)
            if namespace is None:
                raise NamespaceNotFoundError(namespace_id)

            revision_before = namespace.revision
            accepted = 0
            ignored = 0
            for op in ops:
                existing = db.scalar(
                    select(Operation.id).where(
                        Operation.namespace_id == namespace_id,
                        Operation.op_id == op.op_id,
                    )
                )
                if existing is not None:
                    ignored += 1
                    continue
                namespace.revision += 1
                revision = namespace.revision
                db.add(
                    Operation(
                        namespace_id=namespace_id,
                        op_id=op.op_id,
                        device_id=device_id,
                        revision=revision,
                        kind=op.kind,
                        payload=op.payload,
                        logical_time=op.logical_time,
                    )
                )
                _apply_operation(db, namespace_id, revision, op)
                accepted += 1

            db.flush()
            snapshot = build_snapshot(db, namespace_id)
            snapshot_hash = hash_snapshot(snapshot)
            archive = archive_snapshot(
                snapshot_dir,
                namespace_id,
                namespace.revision,
                snapshot,
            )
            db.commit()
            return {
                "revision": namespace.revision,
                "snapshot": snapshot,
                "snapshot_hash": snapshot_hash,
                "accepted_ops": accepted,
                "ignored_ops": ignored,
                "rebased": base_revision != revision_before,
                "snapshot_archive": archive,
            }
        except Exception:
            db.rollback()
            raise


def _apply_operation(
    db: Session,
    namespace_id: str,
    revision: int,
    op: OperationInput,
) -> None:
    payload = op.payload
    if op.kind == "entity_upsert":
        entity = _ensure_entity(
            db,
            namespace_id,
            _required_text(payload, "name", op.op_id),
            revision,
        )
        entity.entity_type = _required_text(payload, "entityType", op.op_id)
        entity.deleted = False
        entity.revision = revision
        return

    if op.kind == "entity_delete":
        name = _required_text(payload, "name", op.op_id)
        entity = db.get(EntityState, (namespace_id, name))
        if entity is None:
            entity = EntityState(
                namespace_id=namespace_id,
                name=name,
                entity_type="unknown",
                deleted=True,
                revision=revision,
            )
            db.add(entity)
        else:
            entity.deleted = True
            entity.revision = revision
        db.execute(
            update(ObservationState)
            .where(
                ObservationState.namespace_id == namespace_id,
                ObservationState.entity_name == name,
            )
            .values(deleted=True, revision=revision)
        )
        db.execute(
            update(RelationState)
            .where(
                RelationState.namespace_id == namespace_id,
                (RelationState.from_name == name) | (RelationState.to_name == name),
            )
            .values(deleted=True, revision=revision)
        )
        return

    if op.kind in {"observation_upsert", "observation_delete"}:
        entity_name = _required_text(payload, "entityName", op.op_id)
        observation = _required_text(payload, "observation", op.op_id)
        _ensure_entity(db, namespace_id, entity_name, revision)
        observation_hash = hashlib.sha256(observation.encode("utf-8")).hexdigest()
        state = db.get(
            ObservationState,
            (namespace_id, entity_name, observation_hash),
        )
        if state is None:
            state = ObservationState(
                namespace_id=namespace_id,
                entity_name=entity_name,
                observation_hash=observation_hash,
                observation=observation,
                deleted=op.kind == "observation_delete",
                revision=revision,
            )
            db.add(state)
        else:
            state.deleted = op.kind == "observation_delete"
            state.revision = revision
        return

    if op.kind in {"relation_upsert", "relation_delete"}:
        from_name = _required_text(payload, "from", op.op_id)
        to_name = _required_text(payload, "to", op.op_id)
        relation_type = _required_text(payload, "relationType", op.op_id)
        _ensure_entity(db, namespace_id, from_name, revision)
        _ensure_entity(db, namespace_id, to_name, revision)
        state = db.get(
            RelationState,
            (namespace_id, from_name, to_name, relation_type),
        )
        if state is None:
            state = RelationState(
                namespace_id=namespace_id,
                from_name=from_name,
                to_name=to_name,
                relation_type=relation_type,
                deleted=op.kind == "relation_delete",
                revision=revision,
            )
            db.add(state)
        else:
            state.deleted = op.kind == "relation_delete"
            state.revision = revision


def _ensure_entity(
    db: Session,
    namespace_id: str,
    name: str,
    revision: int,
) -> EntityState:
    entity = db.get(EntityState, (namespace_id, name))
    if entity is None:
        entity = EntityState(
            namespace_id=namespace_id,
            name=name,
            entity_type="unknown",
            deleted=False,
            revision=revision,
        )
        db.add(entity)
    else:
        entity.deleted = False
        entity.revision = revision
    return entity


def build_snapshot(db: Session, namespace_id: str) -> dict[str, Any]:
    """Build the current graph from active materialized state."""

    entities = db.scalars(
        select(EntityState)
        .where(
            EntityState.namespace_id == namespace_id,
            EntityState.deleted.is_(False),
        )
        .order_by(EntityState.name)
    ).all()
    entity_names = {entity.name for entity in entities}
    observations = db.scalars(
        select(ObservationState)
        .where(
            ObservationState.namespace_id == namespace_id,
            ObservationState.deleted.is_(False),
        )
        .order_by(
            ObservationState.entity_name,
            ObservationState.observation,
        )
    ).all()
    by_entity: dict[str, list[str]] = {name: [] for name in entity_names}
    for observation in observations:
        if observation.entity_name in by_entity:
            by_entity[observation.entity_name].append(observation.observation)
    relations = db.scalars(
        select(RelationState)
        .where(
            RelationState.namespace_id == namespace_id,
            RelationState.deleted.is_(False),
        )
        .order_by(
            RelationState.from_name,
            RelationState.to_name,
            RelationState.relation_type,
        )
    ).all()
    return {
        "entities": [
            {
                "name": entity.name,
                "entityType": entity.entity_type,
                "observations": sorted(set(by_entity.get(entity.name, []))),
            }
            for entity in entities
        ],
        "relations": [
            {
                "from": relation.from_name,
                "to": relation.to_name,
                "relationType": relation.relation_type,
            }
            for relation in relations
            if relation.from_name in entity_names and relation.to_name in entity_names
        ],
    }


def canonical_snapshot(snapshot: dict[str, Any]) -> str:
    """Return deterministic compact JSON for hashing and file output."""

    return json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def hash_snapshot(snapshot: dict[str, Any]) -> str:
    """Hash a canonical memory graph."""

    return hashlib.sha256(canonical_snapshot(snapshot).encode("utf-8")).hexdigest()


def graph_to_jsonl(snapshot: dict[str, Any]) -> str:
    """Render the graph in the reference MCP memory JSONL format."""

    lines: list[str] = []
    for entity in snapshot.get("entities", []):
        lines.append(
            json.dumps(
                {
                    "type": "entity",
                    "name": entity["name"],
                    "entityType": entity["entityType"],
                    "observations": entity["observations"],
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
    for relation in snapshot.get("relations", []):
        lines.append(
            json.dumps(
                {
                    "type": "relation",
                    "from": relation["from"],
                    "to": relation["to"],
                    "relationType": relation["relationType"],
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
    return "\n".join(lines) + ("\n" if lines else "")


def archive_snapshot(
    snapshot_dir: Path | None,
    namespace_id: str,
    revision: int,
    snapshot: dict[str, Any],
) -> str | None:
    """Write one immutable local/object-mounted snapshot."""

    if snapshot_dir is None:
        return None
    namespace_key = hashlib.sha256(namespace_id.encode("utf-8")).hexdigest()[:32]
    directory = snapshot_dir / namespace_key
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{revision:020d}.json"
    if target.exists():
        return str(target)
    temporary = directory / f".{revision}.tmp"
    temporary.write_text(
        json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, target)
    return str(target)
