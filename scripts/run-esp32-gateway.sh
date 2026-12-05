#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
exec .venv/bin/python services/esp32_gateway.py \
  --config config.toml \
  --host "${DSH_ESP32_HOST:-0.0.0.0}" \
  --port "${DSH_ESP32_PORT:-8780}"
