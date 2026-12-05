"""FastAPI application for conflict-safe shared memory sync."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import (
    create_database_engine,
    create_session_factory,
    initialize_database,
)
from .documents import apply_document_sync
from .merge import (
    MemoryOperationError,
    NamespaceNotFoundError,
    apply_sync,
    build_snapshot,
    hash_snapshot,
)
from .models import Device, Namespace
from .schemas import (
    CreateDeviceRequest,
    CreateDeviceResponse,
    CreateNamespaceRequest,
    DocumentSyncRequest,
    DocumentSyncResponse,
    SnapshotResponse,
    SyncRequest,
    SyncResponse,
)
from .security import (
    authenticate_device,
    hash_token,
    new_device_token,
    require_admin,
)
from .settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the memory cloud application."""

    resolved = settings or Settings.from_environment()
    engine = create_database_engine(resolved.database_url)
    factory = create_session_factory(engine)
    initialize_database(engine)
    app = FastAPI(title="DSH Memory Cloud", version="0.1.0")
    app.state.settings = resolved
    app.state.engine = engine
    app.state.factory = factory

    def session_dependency() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    def ensure_namespace(db: Session, namespace_id: str) -> Namespace:
        namespace = db.get(Namespace, namespace_id)
        if namespace is None:
            namespace = Namespace(id=namespace_id, revision=0)
            db.add(namespace)
            db.commit()
        return namespace

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/admin/namespaces")
    def create_namespace(
        body: CreateNamespaceRequest,
        db: Session = Depends(session_dependency),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> dict[str, object]:
        require_admin(resolved, authorization)
        namespace = db.get(Namespace, body.namespace)
        created = namespace is None
        if namespace is None:
            namespace = Namespace(id=body.namespace, revision=0)
            db.add(namespace)
            db.commit()
        return {
            "namespace": namespace.id,
            "revision": namespace.revision,
            "created": created,
        }

    @app.post(
        "/v1/admin/namespaces/{namespace}/devices",
        response_model=CreateDeviceResponse,
    )
    def create_device(
        namespace: str,
        body: CreateDeviceRequest,
        db: Session = Depends(session_dependency),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> CreateDeviceResponse:
        require_admin(resolved, authorization)
        if db.get(Namespace, namespace) is None:
            raise HTTPException(status_code=404, detail="Namespace not found")
        token = new_device_token()
        device = Device(
            id=uuid.uuid4().hex,
            namespace_id=namespace,
            label=body.label.strip(),
            token_hash=hash_token(token),
        )
        db.add(device)
        db.commit()
        return CreateDeviceResponse(
            namespace=namespace,
            device_id=device.id,
            token=token,
            label=device.label,
        )

    @app.post(
        "/v1/namespaces/{namespace}/sync",
        response_model=SyncResponse,
    )
    def sync(
        namespace: str,
        body: SyncRequest,
        db: Session = Depends(session_dependency),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> SyncResponse:
        device = authenticate_device(db, namespace, authorization)
        ensure_namespace(db, device.namespace_id)
        try:
            result = apply_sync(
                db,
                namespace_id=device.namespace_id,
                device_id=device.device_id,
                base_revision=body.base_revision,
                ops=body.ops,
                snapshot_dir=resolved.snapshot_dir,
            )
        except MemoryOperationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except NamespaceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Namespace not found") from exc
        return SyncResponse.model_validate(result)

    @app.get(
        "/v1/namespaces/{namespace}/snapshot",
        response_model=SnapshotResponse,
    )
    def snapshot(
        namespace: str,
        db: Session = Depends(session_dependency),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> SnapshotResponse:
        device = authenticate_device(db, namespace, authorization)
        namespace_row = db.scalar(
            select(Namespace).where(Namespace.id == device.namespace_id)
        )
        if namespace_row is None:
            raise HTTPException(status_code=404, detail="Namespace not found")
        graph = build_snapshot(db, device.namespace_id)
        return SnapshotResponse(
            revision=namespace_row.revision,
            snapshot=graph,
            snapshot_hash=hash_snapshot(graph),
        )

    @app.post(
        "/v1/namespaces/{namespace}/documents/sync",
        response_model=DocumentSyncResponse,
    )
    def sync_documents(
        namespace: str,
        body: DocumentSyncRequest,
        db: Session = Depends(session_dependency),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> DocumentSyncResponse:
        device = authenticate_device(db, namespace, authorization)
        ensure_namespace(db, device.namespace_id)
        try:
            result = apply_document_sync(
                db,
                namespace_id=device.namespace_id,
                device_id=device.device_id,
                base_revision=body.base_revision,
                documents=body.documents,
                snapshot_dir=resolved.snapshot_dir,
            )
        except MemoryOperationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except NamespaceNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Namespace not found") from exc
        return DocumentSyncResponse.model_validate(result)

    return app
