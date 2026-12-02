"""SQLAlchemy tables for namespaces, devices, operation log, and graph state."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    """Return the current timezone-aware UTC time."""

    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for the memory cloud."""


class Namespace(Base):
    """One user memory namespace shared by many devices."""

    __tablename__ = "memory_namespaces"

    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )


class Device(Base):
    """One authenticated device token bound to a namespace."""

    __tablename__ = "memory_devices"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    namespace_id: Mapped[str] = mapped_column(
        String(200),
        ForeignKey("memory_namespaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Operation(Base):
    """Idempotent operation submitted by one device."""

    __tablename__ = "memory_operations"
    __table_args__ = (
        UniqueConstraint("namespace_id", "op_id", name="uq_memory_op_id"),
        UniqueConstraint("namespace_id", "revision", name="uq_memory_revision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    namespace_id: Mapped[str] = mapped_column(
        String(200),
        ForeignKey("memory_namespaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    op_id: Mapped[str] = mapped_column(String(128), nullable=False)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    logical_time: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )


class EntityState(Base):
    """Latest materialized entity state."""

    __tablename__ = "memory_entity_state"

    namespace_id: Mapped[str] = mapped_column(
        String(200),
        ForeignKey("memory_namespaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)


class ObservationState(Base):
    """Latest materialized observation state."""

    __tablename__ = "memory_observation_state"

    namespace_id: Mapped[str] = mapped_column(
        String(200),
        ForeignKey("memory_namespaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    entity_name: Mapped[str] = mapped_column(Text, primary_key=True)
    observation_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    observation: Mapped[str] = mapped_column(Text, nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)


class RelationState(Base):
    """Latest materialized directed relation state."""

    __tablename__ = "memory_relation_state"

    namespace_id: Mapped[str] = mapped_column(
        String(200),
        ForeignKey("memory_namespaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    from_name: Mapped[str] = mapped_column(Text, primary_key=True)
    to_name: Mapped[str] = mapped_column(Text, primary_key=True)
    relation_type: Mapped[str] = mapped_column(Text, primary_key=True)
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)


class DocumentState(Base):
    """Latest materialized Markdown document shared by a namespace."""

    __tablename__ = "memory_document_state"

    namespace_id: Mapped[str] = mapped_column(
        String(200),
        ForeignKey("memory_namespaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    path: Mapped[str] = mapped_column(Text, primary_key=True)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
