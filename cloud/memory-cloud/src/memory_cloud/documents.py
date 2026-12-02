"""Conflict-aware synchronization for durable Markdown agent memory."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .merge import (
    MemoryOperationError,
    NamespaceNotFoundError,
    namespace_write_lock,
)
from .models import DocumentState, Namespace, Operation
from .schemas import DocumentInput

_DELETION_CONFLICT = (
    "\n\n> DSH memory merge conflict: one device requested deletion while this "
    "document changed on another device. The deletion was not applied. Resolve "
    "this note before removing it.\n"
)


@dataclass(frozen=True)
class _Edit:
    start: int
    end: int
    replacement: tuple[str, ...]
    side: str


def content_hash(content: str) -> str:
    """Hash exact UTF-8 document content."""

    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def validate_documents(documents: list[DocumentInput]) -> list[DocumentInput]:
    """Reject duplicate paths before any document in a batch is applied."""

    seen: set[str] = set()
    for document in documents:
        if document.path in seen:
            raise MemoryOperationError(document.op_id, "duplicate document path")
        seen.add(document.path)
        if document.deleted and not document.base_hash:
            raise MemoryOperationError(
                document.op_id,
                "deleting a document requires the previously synced base_hash",
            )
    return documents


def apply_document_sync(
    db: Session,
    *,
    namespace_id: str,
    device_id: str,
    base_revision: int,
    documents: list[DocumentInput],
    snapshot_dir: Path | None,
) -> dict[str, Any]:
    """Merge Markdown updates under the namespace database lock."""

    validate_documents(documents)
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
            conflicts = 0
            for document in documents:
                existing = db.scalar(
                    select(Operation.id).where(
                        Operation.namespace_id == namespace_id,
                        Operation.op_id == document.op_id,
                    )
                )
                if existing is not None:
                    ignored += 1
                    continue

                state = db.get(DocumentState, (namespace_id, document.path))
                current = "" if state is None or state.deleted else state.content
                current_hash = None if state is None else state.content_hash
                incoming_hash = content_hash(document.content)
                action, merged, conflicted = _resolve_document(
                    document,
                    current=current,
                    current_hash=current_hash,
                    current_deleted=state is None or state.deleted,
                )
                if action == "unchanged":
                    continue

                namespace.revision += 1
                revision = namespace.revision
                if state is None:
                    state = DocumentState(
                        namespace_id=namespace_id,
                        path=document.path,
                        content=merged,
                        content_hash=content_hash(merged),
                        deleted=action == "deleted",
                        revision=revision,
                    )
                    db.add(state)
                else:
                    state.content = merged
                    state.content_hash = content_hash(merged) if action != "deleted" else content_hash("")
                    state.deleted = action == "deleted"
                    state.revision = revision
                db.add(
                    Operation(
                        namespace_id=namespace_id,
                        op_id=document.op_id,
                        device_id=device_id,
                        revision=revision,
                        kind="document_merge",
                        payload={
                            "path": document.path,
                            "base_hash": document.base_hash,
                            "incoming_hash": incoming_hash,
                            "action": action,
                            "conflict": conflicted,
                        },
                        logical_time=max(0, int(revision)),
                    )
                )
                accepted += 1
                if conflicted:
                    conflicts += 1

            db.flush()
            snapshot = build_document_snapshot(db, namespace_id)
            snapshot_hash = hash_document_snapshot(snapshot)
            archive = archive_document_snapshot(
                snapshot_dir,
                namespace_id,
                namespace.revision,
                snapshot,
            )
            db.commit()
            return {
                "revision": namespace.revision,
                "documents": snapshot["documents"],
                "snapshot_hash": snapshot_hash,
                "accepted_documents": accepted,
                "ignored_documents": ignored,
                "conflict_documents": conflicts,
                "rebased": base_revision != revision_before,
                "snapshot_archive": archive,
            }
        except Exception:
            db.rollback()
            raise


def build_document_snapshot(
    db: Session,
    namespace_id: str,
) -> dict[str, list[dict[str, Any]]]:
    """Build the active document snapshot in stable path order."""

    rows = db.scalars(
        select(DocumentState)
        .where(
            DocumentState.namespace_id == namespace_id,
            DocumentState.deleted.is_(False),
        )
        .order_by(DocumentState.path)
    ).all()
    return {
        "documents": [
            {
                "path": row.path,
                "content": row.content,
                "content_hash": row.content_hash,
                "revision": row.revision,
            }
            for row in rows
        ]
    }


def hash_document_snapshot(snapshot: dict[str, Any]) -> str:
    """Return a deterministic hash for a document snapshot."""

    canonical = json.dumps(
        snapshot,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def archive_document_snapshot(
    snapshot_dir: Path | None,
    namespace_id: str,
    revision: int,
    snapshot: dict[str, Any],
) -> str | None:
    """Archive one immutable document snapshot beside graph snapshots."""

    if snapshot_dir is None:
        return None
    namespace_key = hashlib.sha256(namespace_id.encode("utf-8")).hexdigest()[:32]
    directory = snapshot_dir / namespace_key / "documents"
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


def merge_document_content(base: str, current: str, incoming: str) -> tuple[str, bool]:
    """Line-merge two edits, falling back to explicit conflict markers."""

    if current == incoming:
        return current, False
    if current == base:
        return incoming, False
    if incoming == base:
        return current, False

    base_lines = base.splitlines(keepends=True)
    current_lines = current.splitlines(keepends=True)
    incoming_lines = incoming.splitlines(keepends=True)
    current_edits = _edits(base_lines, current_lines, "cloud")
    incoming_edits = _edits(base_lines, incoming_lines, "device")
    if _has_cross_conflict(current_edits, incoming_edits):
        return _conflict_document(current, incoming), True

    edits = _dedupe_edits([*current_edits, *incoming_edits])
    edits.sort(key=lambda edit: (edit.start, edit.end, edit.side))
    output: list[str] = []
    cursor = 0
    for edit in edits:
        output.extend(base_lines[cursor:edit.start])
        output.extend(edit.replacement)
        cursor = edit.end
    output.extend(base_lines[cursor:])
    return "".join(output), False


def _resolve_document(
    document: DocumentInput,
    *,
    current: str,
    current_hash: str | None,
    current_deleted: bool,
) -> tuple[str, str, bool]:
    incoming_hash = content_hash(document.content)
    if document.deleted:
        if current_deleted or current_hash is None:
            return "unchanged", current, False
        if document.base_hash == current_hash:
            return "deleted", "", False
        return "conflict", _with_deletion_conflict(current), True

    if not current_deleted and incoming_hash == current_hash:
        return "unchanged", current, False
    if current_hash is None:
        return "updated", document.content, False
    if current_deleted:
        if document.base_hash is not None and incoming_hash == document.base_hash:
            return "unchanged", current, False
        if document.base_hash is None:
            return "updated", document.content, False
        return "conflict", _with_deletion_conflict(document.content), True
    if document.base_hash == current_hash:
        return "updated", document.content, False
    if document.base_hash is not None and incoming_hash == document.base_hash:
        return "unchanged", current, False

    base = document.base_content if document.base_hash is not None else ""
    merged, conflicted = merge_document_content(base, current, document.content)
    if merged == current:
        return "unchanged", current, False
    return ("conflict" if conflicted else "merged"), merged, conflicted


def _edits(
    base: list[str],
    other: list[str],
    side: str,
) -> list[_Edit]:
    matcher = SequenceMatcher(None, base, other, autojunk=False)
    output: list[_Edit] = []
    for tag, base_start, base_end, other_start, other_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        output.append(
            _Edit(
                start=base_start,
                end=base_end,
                replacement=tuple(other[other_start:other_end]),
                side=side,
            )
        )
    return output


def _has_cross_conflict(left: list[_Edit], right: list[_Edit]) -> bool:
    for first in left:
        for second in right:
            if _identical_edit(first, second):
                continue
            if _edits_overlap(first, second):
                return True
    return False


def _identical_edit(left: _Edit, right: _Edit) -> bool:
    return (
        left.start == right.start
        and left.end == right.end
        and left.replacement == right.replacement
    )


def _edits_overlap(left: _Edit, right: _Edit) -> bool:
    left_insert = left.start == left.end
    right_insert = right.start == right.end
    if left_insert and right_insert:
        return False
    if left_insert:
        return right.start < left.start < right.end
    if right_insert:
        return left.start < right.start < left.end
    return max(left.start, right.start) < min(left.end, right.end)


def _dedupe_edits(edits: list[_Edit]) -> list[_Edit]:
    seen: set[tuple[int, int, tuple[str, ...]]] = set()
    output: list[_Edit] = []
    for edit in edits:
        key = (edit.start, edit.end, edit.replacement)
        if key in seen:
            continue
        seen.add(key)
        output.append(edit)
    return output


def _with_deletion_conflict(content: str) -> str:
    return _ensure_newline(content) + _DELETION_CONFLICT


def _conflict_document(current: str, incoming: str) -> str:
    return (
        "<<<<<<< cloud\n"
        + _ensure_newline(current)
        + "=======\n"
        + _ensure_newline(incoming)
        + ">>>>>>> local\n"
    )


def _ensure_newline(content: str) -> str:
    if not content:
        return ""
    return content if content.endswith("\n") else f"{content}\n"
