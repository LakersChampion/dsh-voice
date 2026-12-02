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
    """Authenticate one device token for the addressed namespace."""

    token = bearer_token(authorization)
    device = db.scalar(
        select(Device).where(
            Device.namespace_id == namespace,
            Device.token_hash == hash_token(token),
            Device.revoked.is_(False),
        )
    )
    if device is None:
        raise HTTPException(status_code=401, detail="Unknown or revoked device token")
    device.last_seen_at = utc_now().astimezone(UTC)
    return AuthenticatedDevice(namespace_id=namespace, device_id=device.id)


def require_admin(settings: Settings, authorization: str | None) -> None:
    """Require the configured cloud administrator token."""

    token = bearer_token(authorization)
    if not secrets.compare_digest(token, settings.admin_token):
        raise HTTPException(status_code=403, detail="Administrator token rejected")
