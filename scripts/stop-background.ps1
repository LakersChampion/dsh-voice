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

$processes = @(Get-CimInstance Win32_Process)
$voiceRoot = Join-Path $Root ".venv\Scripts\dsh-voice.exe"
$voiceProcesses = $processes |
    Where-Object {
        $_.CommandLine -and
        $_.CommandLine.Contains($voiceRoot) -and
        $_.CommandLine -match "(--config\s+config\.toml\s+run|run)"
    }
foreach ($process in $voiceProcesses) {
    $ids = [System.Collections.Generic.HashSet[int]]::new()
    $queue = [System.Collections.Generic.Queue[int]]::new()
    $queue.Enqueue([int]$process.ProcessId)
    while ($queue.Count -gt 0) {
        $processId = $queue.Dequeue()
        if (-not $ids.Add($processId)) {
            continue
        }
        $children = $processes |
            Where-Object { [int]$_.ParentProcessId -eq $processId }
        foreach ($child in $children) {
            $queue.Enqueue([int]$child.ProcessId)
        }
    }
    foreach ($processId in $ids) {
        Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
    }
}

Write-Output "Stopped DSH Voice watchdog and voice agent."
