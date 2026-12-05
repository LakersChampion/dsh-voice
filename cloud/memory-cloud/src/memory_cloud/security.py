"""Device and administrator bearer-token authentication."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Device, utc_now
from .settings import Settings


@dataclass(frozen=True)
class AuthenticatedDevice:
    """Authenticated device facts for one request."""

    namespace_id: str
    device_id: str


def hash_token(token: str) -> str:
    """Hash a bearer token before storage or lookup."""

    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_device_token() -> str:
    """Generate a 256-bit URL-safe device token."""

    return secrets.token_urlsafe(32)


def bearer_token(authorization: str | None) -> str:
    """Extract one Bearer token or raise an HTTP authentication failure."""

    if authorization is None:
        raise HTTPException(status_code=401, detail="Missing bearer token")
    scheme, separator, token = authorization.partition(" ")
    if separator != " " or scheme.casefold() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Invalid bearer token")
    return token.strip()


def authenticate_device(
    db: Session,
    namespace: str,
    authorization: str | None,
) -> AuthenticatedDevice:
    """Authenticate a token for a namespace or one of its hierarchical children.

    A namespace token is scoped to its owning namespace, but may access
    descendants such as ``local-user:spk-...``. This lets one home token cover
    the owner's isolated speaker memories without sharing a token across
    different homes.
    """

    token = bearer_token(authorization)
    device = db.scalar(
        select(Device).where(
            Device.token_hash == hash_token(token),
            Device.revoked.is_(False),
        )
    )
    if device is None:
        raise HTTPException(status_code=401, detail="Unknown or revoked device token")
    root_namespace = device.namespace_id
    is_descendant = namespace.startswith(f"{root_namespace}:") and (
        len(namespace) > len(root_namespace) + 1
    )
    if namespace != root_namespace and not is_descendant:
        # Keep the response indistinguishable from an unknown token.
        raise HTTPException(status_code=401, detail="Unknown or revoked device token")
    device.last_seen_at = utc_now().astimezone(UTC)
    return AuthenticatedDevice(namespace_id=namespace, device_id=device.id)


def require_admin(settings: Settings, authorization: str | None) -> None:
    """Require the configured cloud administrator token."""

    token = bearer_token(authorization)
    if not secrets.compare_digest(token, settings.admin_token):
        raise HTTPException(status_code=403, detail="Administrator token rejected")
