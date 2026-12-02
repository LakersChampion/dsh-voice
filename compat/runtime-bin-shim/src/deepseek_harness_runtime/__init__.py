"""Resolve an explicitly configured local DSH launcher for source development."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def resolve_bundled_launch_args() -> tuple[str, ...]:
    """Resolve DSH_BIN for SDK callers that did not pass ``dsh_bin`` explicitly."""

    configured = os.environ.get("DSH_BIN", "").strip()
    if not configured:
        raise FileNotFoundError(
            "This source checkout has no bundled runtime executable. "
            "Set DSH_BIN or pass dsh_bin to DeepSeekHarness."
        )
    return (str(Path(configured).expanduser().resolve()),)


def main() -> None:
    """Fail clearly when the resolver shim is invoked as an executable."""

    print(
        "The development shim has no embedded DSH runtime. "
        "Use the project's .runtime dsh launcher.",
        file=sys.stderr,
    )
    raise SystemExit(2)
