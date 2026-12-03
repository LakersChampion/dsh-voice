$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Watchdog = Join-Path $PSScriptRoot "watchdog.ps1"
$watchdogs = Get-CimInstance Win32_Process |
    Where-Object {
        $_.CommandLine -and
        $_.Name -match "^(powershell|pwsh)(\.exe)?$" -and
        $_.CommandLine.Contains($Watchdog)
    }
foreach ($process in $watchdogs) {
    Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
}

$voiceRoot = Join-Path $Root ".venv\Scripts\dsh-voice.exe"
$voiceProcesses = Get-CimInstance Win32_Process |
    Where-Object {
        $_.CommandLine -and
        $_.CommandLine.Contains($voiceRoot) -and
        $_.CommandLine -match "(--config\s+config\.toml\s+run|run)"
    }
foreach ($process in $voiceProcesses) {
    Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
}

Write-Output "Stopped DSH Voice watchdog and voice agent."
