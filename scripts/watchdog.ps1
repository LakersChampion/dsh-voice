param(
    [int]$RestartDelaySeconds = 5
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$ScriptPath = $MyInvocation.MyCommand.Path
$LogDirectory = Join-Path $Root "data\logs"
$LockPath = Join-Path $LogDirectory "watchdog.pid"
$WatchdogLog = Join-Path $LogDirectory "watchdog.log"
$Exe = Join-Path $Root ".venv\Scripts\dsh-voice.exe"

Set-Location -LiteralPath $Root
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
New-Item -ItemType Directory -Force -Path $LogDirectory | Out-Null

function Write-WatchdogLog {
    param([string]$Message)
    $line = "{0:o} {1}" -f (Get-Date), $Message
    Add-Content -LiteralPath $WatchdogLog -Value $line -Encoding utf8
}

if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) {
    throw "Voice executable not found: $Exe. Run scripts\setup.ps1 first."
}

if (Test-Path -LiteralPath $LockPath) {
    $existingPid = (Get-Content -LiteralPath $LockPath -Raw -ErrorAction SilentlyContinue).Trim()
    if ($existingPid -match "^\d+$") {
        $existing = Get-CimInstance Win32_Process -Filter "ProcessId = $existingPid" `
            -ErrorAction SilentlyContinue
        if ($existing -and $existing.CommandLine -like "*$ScriptPath*") {
            Write-Output "DSH Voice watchdog is already running (PID $existingPid)."
            exit 0
        }
    }
}

Set-Content -LiteralPath $LockPath -Value $PID -Encoding ascii
$child = $null
try {
    Write-WatchdogLog "watchdog started (PID $PID)"
    while ($true) {
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $stdout = Join-Path $LogDirectory "dsh-voice.out.log"
        $stderr = Join-Path $LogDirectory "dsh-voice.err.log"
        try {
            Write-WatchdogLog "starting voice agent ($stamp)"
            $child = Start-Process `
                -FilePath $Exe `
                -ArgumentList @("--config", "config.toml", "run") `
                -WorkingDirectory $Root `
                -RedirectStandardOutput $stdout `
                -RedirectStandardError $stderr `
                -WindowStyle Hidden `
                -PassThru
            Write-WatchdogLog "voice agent started (PID $($child.Id))"
            $child.WaitForExit()
            $exitCode = $child.ExitCode
            Write-WatchdogLog "voice agent exited with code $exitCode"
        }
        catch {
            Write-WatchdogLog "voice agent launch failed: $($_.Exception.Message)"
        }
        finally {
            $child = $null
        }
        Write-WatchdogLog "restarting in $RestartDelaySeconds seconds"
        Start-Sleep -Seconds $RestartDelaySeconds
    }
}
finally {
    if ($child -and -not $child.HasExited) {
        Stop-Process -Id $child.Id -Force -ErrorAction SilentlyContinue
    }
    $owner = Get-Content -LiteralPath $LockPath -Raw -ErrorAction SilentlyContinue
    if ($owner -and $owner.Trim() -eq "$PID") {
        Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue
    }
    Write-WatchdogLog "watchdog stopped (PID $PID)"
}
