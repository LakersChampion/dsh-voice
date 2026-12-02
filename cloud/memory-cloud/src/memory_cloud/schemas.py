"""HTTP request and response models."""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

OperationKind = Literal[
    "entity_upsert",
    "entity_delete",
    "observation_upsert",
    "observation_delete",
    "relation_upsert",
    "relation_delete",
]


class OperationInput(BaseModel):
    """One idempotent memory mutation from a device."""

    model_config = ConfigDict(extra="forbid")

    op_id: str = Field(min_length=8, max_length=128)
    kind: OperationKind
    logical_time: int = Field(ge=0)
    payload: dict[str, Any]


class SyncRequest(BaseModel):
    """Device push request. Revisions are hints; merge never trusts them for locking."""

    model_config = ConfigDict(extra="forbid")

    base_revision: int = Field(default=0, ge=0)
    ops: list[OperationInput] = Field(default_factory=list, max_length=1000)


class SyncResponse(BaseModel):
    """Merged authoritative snapshot after one sync request."""

    revision: int
    snapshot: dict[str, Any]
    snapshot_hash: str
    accepted_ops: int
    ignored_ops: int
    rebased: bool
    snapshot_archive: str | None = None


class SnapshotResponse(BaseModel):
    """Read-only merged snapshot."""

    revision: int
    snapshot: dict[str, Any]
    snapshot_hash: str


class DocumentInput(BaseModel):
    """One conflict-aware Markdown file update from a device."""

    model_config = ConfigDict(extra="forbid")

    op_id: str = Field(min_length=8, max_length=128)
    path: str = Field(min_length=4, max_length=240)
    base_hash: str | None = Field(
        default=None,
        pattern=r"^[a-f0-9]{64}$",
    )
    base_content: str = Field(default="", max_length=262_144)
    content: str = Field(default="", max_length=262_144)
    deleted: bool = False

    @field_validator("path")
    @classmethod
    def _safe_path(cls, value: str) -> str:
        normalized = value.replace("\\", "/").strip()
        parts = normalized.split("/")
        if (
            normalized.startswith("/")
            or not normalized.endswith(".md")
            or any(part in {"", ".", ".."} for part in parts)
            or "\x00" in normalized
        ):
            raise ValueError("path must be a safe relative Markdown path")
        return normalized

    @model_validator(mode="after")
    def _consistent_payload(self) -> DocumentInput:
        if self.deleted and self.content:
            raise ValueError("deleted documents must not include content")
        if self.base_hash is not None:
            actual = hashlib.sha256(self.base_content.encode("utf-8")).hexdigest()
            if actual != self.base_hash:
                raise ValueError("base_hash does not match base_content")
        return self


class DocumentSyncRequest(BaseModel):
    """Merge one batch of Markdown files into the namespace."""

    model_config = ConfigDict(extra="forbid")

    base_revision: int = Field(default=0, ge=0)
    documents: list[DocumentInput] = Field(default_factory=list, max_length=256)


class DocumentSnapshotItem(BaseModel):
    """Current active Markdown content returned by the cloud."""

    path: str
    content: str
    content_hash: str
    revision: int


class DocumentSyncResponse(BaseModel):
    """Merged Markdown snapshot after conflict-aware synchronization."""

    revision: int
    documents: list[DocumentSnapshotItem]
    snapshot_hash: str
    accepted_documents: int
    ignored_documents: int
    conflict_documents: int
    rebased: bool
    snapshot_archive: str | None = None


class CreateNamespaceRequest(BaseModel):
    """Admin request to create or reuse a namespace."""

    namespace: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")


class CreateDeviceRequest(BaseModel):
    """Admin request to issue a device token."""

    label: str = Field(min_length=1, max_length=200)


class CreateDeviceResponse(BaseModel):
    """Device identity plus the one-time plaintext token."""

    namespace: str
    device_id: str
    token: str
    label: str
