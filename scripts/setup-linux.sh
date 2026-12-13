#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y \
    python3 python3-venv python3-pip \
    build-essential curl ca-certificates libportaudio2 libopus0
fi

NODE_VERSION="v24.22.3"
NODE_DIR="$ROOT/.tools/node-${NODE_VERSION}-linux-x64"
if ! command -v node >/dev/null 2>&1 || [[ "$(node -p 'process.versions.node' 2>/dev/null || true)" < "24.9.0" ]]; then
  mkdir -p "$ROOT/.tools"
  if [[ ! -x "$NODE_DIR/bin/node" ]]; then
    curl -fsSL "https://nodejs.org/dist/${NODE_VERSION}/node-${NODE_VERSION}-linux-x64.tar.xz" \
      | tar -xJ -C "$ROOT/.tools"
  fi
  export PATH="$NODE_DIR/bin:$PATH"
fi
export PATH="$NODE_DIR/bin:$PATH"

if [[ ! -x ".venv/bin/python" ]]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[esp32]"
.venv/bin/python -m pip install --no-build-isolation --no-deps -e "./compat/runtime-bin-shim"
.venv/bin/python -m pip install --no-build-isolation --no-deps -e "./cloud/memory-cloud"

DSH_SDK_PATH="${DSH_SDK_PATH:-$HOME/deepseek-harness/python/sdk}"
if [[ -d "$DSH_SDK_PATH" ]]; then
  .venv/bin/python -m pip install --no-build-isolation --no-deps -e "$DSH_SDK_PATH"
else
  echo "Warning: DSH SDK source not found at $DSH_SDK_PATH" >&2
  echo "Set DSH_SDK_PATH to the deepseek-harness/python/sdk directory." >&2
fi

npm install --prefix .runtime \
  "@deepseek-ai/dsh@0.2.3-alpha.3" \
  "@modelcontextprotocol/server-memory@2026.7.4"

if [[ ! -x "$ROOT/.tools/pnpm/bin/pnpm" ]]; then
  npm install --global --prefix "$ROOT/.tools/pnpm" pnpm@10.12.1
fi
export PATH="$ROOT/.tools/pnpm/bin:$PATH"

if [[ ! -x ".sensevoice-venv/bin/python" ]]; then
  python3 -m venv .sensevoice-venv
fi
if ! .sensevoice-venv/bin/python -c "import torch, funasr, kaldi_native_fbank, sherpa_onnx" 2>/dev/null; then
  .sensevoice-venv/bin/python -m pip install --upgrade pip
  .sensevoice-venv/bin/python -m pip install --index-url https://download.pytorch.org/whl/cpu torch
.sensevoice-venv/bin/python -m pip install \
    "funasr==1.4.14" \
    "kaldi-native-fbank" \
    "sherpa-onnx"
fi

mkdir -p models data
SPEAKER_MODEL="models/wespeaker_zh_cnceleb_resnet34.onnx"
if [[ ! -f "$SPEAKER_MODEL" ]]; then
  curl -fL "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_zh_cnceleb_resnet34.onnx" \
    -o "$SPEAKER_MODEL"
fi

if [[ ! -f .env ]]; then
  cp .env.example .env
fi
if [[ ! -f config.toml ]]; then
  cp config.linux.example.toml config.toml
fi

export DSH_HOME="$ROOT/data/dsh-home"
DSH_JS="$ROOT/.runtime/node_modules/@deepseek-ai/dsh/lib/bin.js"
ensure_bundle() {
  local name="$1"
  local path="$2"
  local manifest="$DSH_HOME/profiles/sdk/package.json"
  if [[ -f "$manifest" ]] && grep -Fq "\"$name\"" "$manifest"; then
    return 0
  fi
  node "$DSH_JS" plugin --profile sdk add "file:$path"
}

ensure_bundle "@dsh-voice/dsh-presence" "$ROOT/plugins/dsh-presence"
ensure_bundle "@dsh-voice/dsh-memory-sync" "$ROOT/plugins/dsh-memory-sync"
ensure_bundle "@dsh-voice/dsh-agent-brain" "$ROOT/plugins/dsh-agent-brain"
ensure_bundle "@dsh-voice/dsh-identity-fusion" "$ROOT/plugins/dsh-identity-fusion"
ensure_bundle "@dsh-voice/dsh-xiaozhi" "$ROOT/plugins/dsh-xiaozhi"

echo "Linux setup complete."
echo "Edit .env and set DEEPSEEK_API_KEY, DOUBAO_API_KEY if used, and DSH_ESP32_TOKEN."
echo "Then run: bash scripts/run-esp32-gateway.sh"
