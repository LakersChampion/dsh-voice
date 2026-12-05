#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PG_PASS="$(openssl rand -hex 24)"
ADMIN_TOKEN="$(openssl rand -hex 24)"

sudo pg_ctlcluster 16 main start >/dev/null 2>&1 || true
if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='dsh'" | grep -q 1; then
  sudo -u postgres psql -v ON_ERROR_STOP=1 \
    -c "CREATE ROLE dsh LOGIN PASSWORD '$PG_PASS';" >/dev/null
fi
sudo -u postgres psql -v ON_ERROR_STOP=1 \
  -c "ALTER ROLE dsh WITH PASSWORD '$PG_PASS';" >/dev/null
if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='memory_cloud'" | grep -q 1; then
  sudo -u postgres createdb -O dsh memory_cloud
fi

umask 077
printf '%s\n' \
  "POSTGRES_PASSWORD=$PG_PASS" \
  "MEMORY_DATABASE_URL=postgresql+psycopg://dsh:$PG_PASS@127.0.0.1:5432/memory_cloud" \
  "MEMORY_CLOUD_ADMIN_TOKEN=$ADMIN_TOKEN" \
  "MEMORY_SNAPSHOT_DIR=$ROOT/data/cloud/snapshots" \
  > .cloud.env

mkdir -p data/cloud/snapshots
.venv/bin/python -m pip install -e ./cloud/memory-cloud
printf 'Linux PostgreSQL and memory-cloud dependencies are ready.\n'
