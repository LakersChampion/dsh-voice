$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

Write-Host "[1/7] Python and plugin tests"
& ".venv\Scripts\python.exe" -m pytest -q
$node = "E:\dsharness\软件\.tools\node-v24.22.3-win-x64\node.exe"
Push-Location "plugins\dsh-presence"
try {
    & $node --test
} finally {
    Pop-Location
}
Push-Location "plugins\dsh-memory-sync"
try {
    & $node --test
} finally {
    Pop-Location
}
Push-Location "plugins\dsh-agent-brain"
try {
    & $node --test
} finally {
    Pop-Location
}
Push-Location "plugins\dsh-identity-fusion"
try {
    & $node --test
} finally {
    Pop-Location
}
Push-Location "cloud\memory-cloud"
try {
    & "..\..\.venv\Scripts\python.exe" -m pytest -q
} finally {
    Pop-Location
}

Write-Host "[2/7] Pipecat Smart Turn and embedding"
& ".venv\Scripts\python.exe" "scripts\verify-pipecat.py" "config.toml"

Write-Host "[3/7] Real DSH pipeline with mocked DeepSeek"
$env:RUN_DSH_INTEGRATION = "1"
& ".venv\Scripts\python.exe" -m pytest tests\test_real_dsh_pipeline.py -q
$env:RUN_CLOUD_INTEGRATION = "1"
& ".venv\Scripts\python.exe" -m pytest tests\test_cloud_sync_e2e.py -q

Write-Host "[4/7] DSH SDK handshake and plugin load"
$env:DEEPSEEK_API_KEY = "dummy-self-test"
$env:DSH_PHONE_MAC = "AA:BB:CC:DD:EE:FF"
$env:DSH_PRESENCE_DB = Join-Path $PWD "data\presence\self-test.sqlite"
$env:DSH_AGENT_BRAIN_DIR = Join-Path $PWD "data\agent-brain"
$env:DSH_MEMORY_CLOUD_URL = "http://127.0.0.1:9"
$env:DSH_MEMORY_CLOUD_TOKEN = "self-test-token"
$env:DSH_MEMORY_SYNC_PREFLIGHT = "0"
& ".venv\Scripts\python.exe" -c @"
import time
from dsh_voice.config import load_config
from dsh_voice.dsh_bridge import DshAgentBridge
config = load_config("config.toml")
bridge = DshAgentBridge(config)
bridge.start()
time.sleep(2)
bridge.close()
print("DSH_SDK_HANDSHAKE_OK")
"@

Write-Host "[5/7] Plugin profile install check"
$presencePackage = Join-Path $PWD "data\dsh-home\profiles\sdk\node_modules\@dsh-voice\dsh-presence\package.json"
if (-not (Test-Path -LiteralPath $presencePackage)) {
    throw "Presence plugin is not installed in the DSH profile"
}
$memorySyncPackage = Join-Path $PWD "data\dsh-home\profiles\sdk\node_modules\@dsh-voice\dsh-memory-sync\package.json"
if (-not (Test-Path -LiteralPath $memorySyncPackage)) {
    throw "Memory sync plugin is not installed in the DSH profile"
}
$agentBrainPackage = Join-Path $PWD "data\dsh-home\profiles\sdk\node_modules\@dsh-voice\dsh-agent-brain\package.json"
if (-not (Test-Path -LiteralPath $agentBrainPackage)) {
    throw "Agent Brain plugin is not installed in the DSH profile"
}
$identityPackage = Join-Path $PWD "data\dsh-home\profiles\sdk\node_modules\@dsh-voice\dsh-identity-fusion\package.json"
if (-not (Test-Path -LiteralPath $identityPackage)) {
    throw "Identity fusion plugin is not installed in the DSH profile"
}
Write-Host "DSH_PLUGINS_INSTALLED"

Write-Host "[6/7] Agent Brain storage"
$agentBrainMemory = Join-Path $PWD "data\agent-brain\MEMORY.md"
if (-not (Test-Path -LiteralPath $agentBrainMemory)) {
    throw "Agent Brain did not initialize MEMORY.md"
}
Write-Host "AGENT_BRAIN_READY"

Write-Host "[7/7] Doctor"
$env:DEEPSEEK_API_KEY = "dummy-doctor"
& ".venv\Scripts\dsh-voice.exe" --config config.toml doctor
