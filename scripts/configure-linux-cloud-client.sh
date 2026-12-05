#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ ! -f .device.token || ! -f .cloud.env ]]; then
  echo "Run scripts/setup-linux-db.sh first." >&2
  exit 1
fi

TOKEN="$(.venv/bin/python -c 'import json; print(json.load(open(".device.token"))["token"])')"
DEVICE_ID="$(.venv/bin/python -c 'import json; print(json.load(open(".device.token"))["device_id"])')"

.venv/bin/python - "$TOKEN" "$DEVICE_ID" <<'PY'
from pathlib import Path
import sys

token, device_id = sys.argv[1], sys.argv[2]
path = Path(".env")
lines = path.read_text(encoding="utf-8").splitlines()
values = {
    "DSH_MEMORY_CLOUD_URL": "http://127.0.0.1:8090",
    "DSH_MEMORY_CLOUD_TOKEN": token,
    "DSH_MEMORY_CLOUD_NAMESPACE": "local-user",
    "DSH_MEMORY_SYNC_DEVICE_ID": device_id,
}
for key, value in values.items():
    prefix = f"{key}="
    for index, line in enumerate(lines):
        if line.startswith(prefix):
            lines[index] = prefix + value
            break
    else:
        lines.append(prefix + value)
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY

chmod 600 .env
echo "Linux memory cloud client configured."
