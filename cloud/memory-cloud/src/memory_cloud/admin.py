"""Local administrative CLI for namespaces and device tokens."""

from __future__ import annotations

import argparse
import json
import uuid

from .database import (
    create_database_engine,
    create_session_factory,
    initialize_database,
)
from .models import Device, Namespace
from .security import hash_token, new_device_token
from .settings import Settings


def build_parser() -> argparse.ArgumentParser:
    """Build the administrative argument parser."""

    parser = argparse.ArgumentParser(prog="dsh-memory-cloud-admin")
    subcommands = parser.add_subparsers(dest="command", required=True)
    namespace = subcommands.add_parser("create-namespace")
    namespace.add_argument("namespace")
    device = subcommands.add_parser("create-device")
    device.add_argument("namespace")
    device.add_argument("label")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Create a namespace or issue one device token."""

    args = build_parser().parse_args(argv)
    settings = Settings.from_environment()
    engine = create_database_engine(settings.database_url)
    initialize_database(engine)
    factory = create_session_factory(engine)
    with factory() as db:
        if args.command == "create-namespace":
            namespace = db.get(Namespace, args.namespace)
            if namespace is None:
                namespace = Namespace(id=args.namespace, revision=0)
                db.add(namespace)
                db.commit()
            print(
                json.dumps(
                    {
                        "namespace": namespace.id,
                        "revision": namespace.revision,
                    }
                )
            )
            return 0
        if args.command == "create-device":
            if db.get(Namespace, args.namespace) is None:
                raise SystemExit(f"Namespace not found: {args.namespace}")
            token = new_device_token()
            device = Device(
                id=uuid.uuid4().hex,
                namespace_id=args.namespace,
                label=args.label,
                token_hash=hash_token(token),
            )
            db.add(device)
            db.commit()
            print(
                json.dumps(
                    {
                        "namespace": args.namespace,
                        "device_id": device.id,
                        "label": device.label,
                        "token": token,
                    }
                )
            )
            return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
