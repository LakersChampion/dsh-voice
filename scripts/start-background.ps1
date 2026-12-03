$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Watchdog = Join-Path $PSScriptRoot "watchdog.ps1"
$scriptMatches = Get-CimInstance Win32_Process |
    Where-Object {
        $_.CommandLine -and
        $_.Name -match "^(powershell|pwsh)(\.exe)?$" -and
        $_.CommandLine.Contains($Watchdog)
    }
if ($scriptMatches) {
    Write-Output "DSH Voice watchdog is already running."
    exit 0
}

$shell = (Get-Command powershell.exe -ErrorAction SilentlyContinue).Source
if (-not $shell) {
    $shell = (Get-Command pwsh.exe -ErrorAction Stop).Source
}
$arguments = @(
    "-NoProfile",
    "-ExecutionPolicy",
    "Bypass",
    "-File",
    $Watchdog
)
$process = Start-Process `
    -FilePath $shell `
    -ArgumentList $arguments `
    -WorkingDirectory $Root `
    -WindowStyle Hidden `
    -PassThru
Write-Output "Started DSH Voice watchdog (PID $($process.Id))."
