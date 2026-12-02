"""Database engine and session construction."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, make_url
from sqlalchemy.orm import Session, sessionmaker

from .models import Base


def create_database_engine(database_url: str) -> Engine:
    """Create an engine configured for SQLite development or PostgreSQL production."""

    parsed_url = make_url(database_url)
    if parsed_url.drivername.startswith("sqlite") and parsed_url.database not in {
        None,
        "",
        ":memory:",
    }:
        Path(parsed_url.database).expanduser().parent.mkdir(
            parents=True,
            exist_ok=True,
        )
    connect_args = (
        {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    )
    engine = create_engine(database_url, future=True, connect_args=connect_args)
    if database_url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create the service's SQLAlchemy session factory."""

    return sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


def initialize_database(engine: Engine) -> None:
    """Create all tables. Production deployments can replace this with migrations."""

    Base.metadata.create_all(engine)


def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Yield a session and always close it."""

    session = factory()
    try:
        yield session
    finally:
        session.close()
