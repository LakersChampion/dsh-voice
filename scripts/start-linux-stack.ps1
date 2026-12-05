param(
    [string]$Distro = "Ubuntu-24.04",
    [string]$LinuxRoot = "/home/dsh/dsh-voice"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$startupFolder = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
$startupFile = Join-Path $startupFolder "dsh-voice-linux.vbs"
$launcher = Join-Path $RepoRoot "scripts\dsh-voice-linux-startup.vbs"
New-Item -ItemType Directory -Path $startupFolder -Force | Out-Null
Copy-Item -LiteralPath $launcher -Destination $startupFile -Force

function Test-Gateway {
    try {
        $response = Invoke-WebRequest `
            -UseBasicParsing `
            -TimeoutSec 3 `
            -Uri "http://127.0.0.1:8780/health"
        return $response.StatusCode -eq 200
    }
    catch {
        return $false
    }
}

if (Test-Gateway) {
    Write-Host "DSH Voice gateway is already running."
    exit 0
}

Start-Process `
    -FilePath "explorer.exe" `
    -ArgumentList $launcher | Out-Null

$deadline = (Get-Date).AddSeconds(90)
do {
    Start-Sleep -Seconds 3
    if (Test-Gateway) {
        Write-Host "DSH Voice gateway started."
        exit 0
    }
} while ((Get-Date) -lt $deadline)

Write-Error "DSH Voice gateway did not become healthy within 90 seconds."
exit 1
