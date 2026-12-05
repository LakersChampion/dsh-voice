#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y \
    python3 python3-venv python3-pip \
    build-essential curl ca-certificates libportaudio2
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

if [[ ! -x ".venv/bin/python" ]]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[esp32]"

npm install --prefix .runtime \
  "@deepseek-ai/dsh@0.2.3-alpha.3" \
  "@modelcontextprotocol/server-memory@2026.7.4"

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

echo "Linux setup complete."
echo "Edit .env and set DEEPSEEK_API_KEY, DOUBAO_API_KEY if used, and DSH_ESP32_TOKEN."
echo "Then run: bash scripts/run-esp32-gateway.sh"
