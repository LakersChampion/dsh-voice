param(
    [string]$PypiIndex = "https://mirrors.aliyun.com/pypi/simple",
    [string]$NodeDir = "E:\dsharness\软件\.tools\node-v24.22.3-win-x64"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path -LiteralPath (Join-Path $NodeDir "node.exe"))) {
    throw "Node 24 was not found at $NodeDir"
}
$shimsDir = Join-Path $NodeDir "node_modules\corepack\shims"
$env:PATH = "$NodeDir;$shimsDir;$env:PATH"

if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    python -m venv .venv
}

& ".venv\Scripts\python.exe" -m pip install --index-url $PypiIndex hatchling editables
& ".venv\Scripts\python.exe" -m pip install --index-url $PypiIndex --no-build-isolation -e ".[test]"
& ".venv\Scripts\python.exe" -m pip install --index-url $PypiIndex --no-build-isolation -e ".\cloud\memory-cloud"
& ".venv\Scripts\python.exe" -m pip install --index-url $PypiIndex --no-build-isolation --no-deps -e ".\compat\runtime-bin-shim"
& ".venv\Scripts\python.exe" -m pip install --index-url $PypiIndex --no-build-isolation --no-deps -e "E:\dsharness\软件\deepseek-harness\python\sdk"

if (-not (Test-Path -LiteralPath ".pipecat-venv\Scripts\python.exe")) {
    python -m venv .pipecat-venv
}
& ".pipecat-venv\Scripts\python.exe" -m ensurepip --upgrade
& ".pipecat-venv\Scripts\python.exe" -m pip install --index-url $PypiIndex `
    "pipecat-ai==1.17.0" `
    "pipecat-resampler==0.2.0" `
    "fastembed==0.9.1"
& ".pipecat-venv\Scripts\python.exe" "scripts\preload-pipecat-models.py"
& (Join-Path $PSScriptRoot "setup-sensevoice.ps1") -PypiIndex $PypiIndex

New-Item -ItemType Directory -Path ".runtime" -Force | Out-Null
& (Join-Path $NodeDir "npm.cmd") install --prefix ".runtime" `
    "@deepseek-ai/dsh@0.2.3-alpha.3" `
    "@modelcontextprotocol/server-memory@2026.7.4"

$env:DSH_HOME = Join-Path $Root "data\dsh-home"
function Ensure-LocalBundle {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    $profileManifest = Join-Path $env:DSH_HOME "profiles\sdk\package.json"
    if (Test-Path -LiteralPath $profileManifest) {
        $manifest = Get-Content -LiteralPath $profileManifest -Raw | ConvertFrom-Json
        if ($manifest.dsh.profile.bundles -contains $Name) {
            Write-Host "Bundle already enabled: $Name"
            return
        }
    }
    & ".runtime\node_modules\.bin\dsh.cmd" plugin --profile sdk add `
        "file:$Path"
}

Ensure-LocalBundle -Name "@dsh-voice/dsh-presence" `
    -Path (Join-Path $Root "plugins\dsh-presence")
Ensure-LocalBundle -Name "@dsh-voice/dsh-memory-sync" `
    -Path (Join-Path $Root "plugins\dsh-memory-sync")
Ensure-LocalBundle -Name "@dsh-voice/dsh-agent-brain" `
    -Path (Join-Path $Root "plugins\dsh-agent-brain")
Ensure-LocalBundle -Name "@dsh-voice/dsh-identity-fusion" `
    -Path (Join-Path $Root "plugins\dsh-identity-fusion")
Ensure-LocalBundle -Name "@dsh-voice/dsh-xiaozhi" `
    -Path (Join-Path $Root "plugins\dsh-xiaozhi")

if (-not (Test-Path -LiteralPath ".env")) {
    Copy-Item -LiteralPath ".env.example" -Destination ".env"
}
if (-not (Test-Path -LiteralPath "config.toml")) {
    Copy-Item -LiteralPath "config.example.toml" -Destination "config.toml"
}

Write-Host ""
Write-Host "Setup complete."
Write-Host "Edit .env and set DEEPSEEK_API_KEY."
Write-Host "Run '.\scripts\run.ps1 presence-discover', then set DSH_PHONE_MAC."
Write-Host "For multi-device memory, start cloud/memory-cloud and set DSH_MEMORY_CLOUD_*."
Write-Host "Then run: .\scripts\run.ps1 doctor --audio"
