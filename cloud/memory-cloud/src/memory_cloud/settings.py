"""Environment-backed cloud service configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Deployment settings for the memory cloud."""

    database_url: str
    admin_token: str
    snapshot_dir: Path
    host: str
    port: int

    @classmethod
    def from_environment(cls) -> Settings:
        """Read deployment settings from environment variables."""

        return cls(
            database_url=os.environ.get(
                "MEMORY_DATABASE_URL",
                "sqlite:///./data/memory-cloud.sqlite",
            ),
            admin_token=os.environ.get("MEMORY_CLOUD_ADMIN_TOKEN", "dev-admin-token"),
            snapshot_dir=Path(
                os.environ.get("MEMORY_SNAPSHOT_DIR", "./data/snapshots")
            ).expanduser(),
            host=os.environ.get("MEMORY_CLOUD_HOST", "127.0.0.1"),
            port=int(os.environ.get("MEMORY_CLOUD_PORT", "8090")),
        )
