#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p data/logs

if command -v pg_ctlcluster >/dev/null 2>&1; then
  sudo pg_ctlcluster 16 main start >/dev/null 2>&1 || true
fi

memory_pid=""
if ! curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8090/health >/dev/null 2>&1; then
  bash scripts/run-memory-cloud.sh >data/logs/memory-cloud.log 2>&1 &
  memory_pid=$!
  for _ in $(seq 1 60); do
    if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8090/health >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
  if ! curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8090/health >/dev/null 2>&1; then
    tail -80 data/logs/memory-cloud.log >&2 || true
    kill "$memory_pid" >/dev/null 2>&1 || true
    exit 1
  fi
fi

cleanup() {
  if [[ -n "$memory_pid" ]]; then
    kill "$memory_pid" >/dev/null 2>&1 || true
    wait "$memory_pid" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

bash scripts/run-esp32-gateway.sh >>data/logs/esp32-gateway.log 2>&1
