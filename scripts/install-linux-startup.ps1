$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$startupFolder = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
$source = Join-Path $RepoRoot "scripts\dsh-voice-linux-startup.vbs"
$target = Join-Path $startupFolder "dsh-voice-linux.vbs"

New-Item -ItemType Directory -Path $startupFolder -Force | Out-Null
Copy-Item -LiteralPath $source -Destination $target -Force
Write-Host "Installed Linux stack startup launcher: $target"
