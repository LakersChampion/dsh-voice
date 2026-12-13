param(
    [switch]$Watch,
    [int]$IntervalSeconds = 3
)

# 一屏看清 DSH Voice 有没有在跑、在听什么、最近一轮说了什么。
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $Root "data\logs"
$VoiceLog = Join-Path $LogDir "dsh-voice.log"
$ErrLog = Join-Path $LogDir "dsh-voice.err.log"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

function Get-Health {
    param([string]$Url, [string]$Path = "/health")
    try {
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $r = Invoke-WebRequest -Uri ($Url + $Path) -TimeoutSec 2 -UseBasicParsing
        $sw.Stop()
        if ($r.StatusCode -eq 200) {
            return @{ ok = $true; text = ("up {0} ms" -f $sw.ElapsedMilliseconds) }
        }
        return @{ ok = $false; text = ("HTTP " + $r.StatusCode) }
    }
    catch {
        return @{ ok = $false; text = "down" }
    }
}

function Read-Tail {
    param([string]$Path, [int]$Count = 600)
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    try { return @(Get-Content -LiteralPath $Path -Encoding UTF8 -Tail $Count) }
    catch { return @() }
}

function Get-Snapshot {
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine }
    $watchdog = @($procs | Where-Object { $_.CommandLine -match "watchdog\.ps1" })
    $agent = @($procs | Where-Object { $_.CommandLine -match 'dsh-voice\.exe"' -and $_.CommandLine -match ' run' -and $_.CommandLine -notmatch "python\.exe" })

    $errLines = Read-Tail -Path $ErrLog
    $listenIndex = -1
    $failIndex = -1
    for ($i = 0; $i -lt $errLines.Count; $i++) {
        if ($errLines[$i] -match "^Listening on") { $listenIndex = $i }
        if ($errLines[$i] -match "^audio unavailable") { $failIndex = $i }
    }

    if ($listenIndex -ge 0 -and $listenIndex -gt $failIndex) {
        $microphone = "监听中（音频流已打开）"
        $micOk = $true
    }
    elseif ($failIndex -ge 0) {
        $attempt = [regex]::Match($errLines[$failIndex], "attempt \d+").Value
        $reason = $errLines[$failIndex]
        $reason = $reason -replace "^audio unavailable \([^)]*\):\s*", ""
        $microphone = "打不开 (" + $attempt + ") " + $reason
        $micOk = $false
    }
    else {
        $microphone = "未知（还没开始录音）"
        $micOk = $false
    }

    $voiceLines = Read-Tail -Path $VoiceLog -Count 1200
    $users = @($voiceLines | Where-Object { $_ -match "User transcript: " })
    $replies = @($voiceLines | Where-Object { $_ -match "Assistant response: " })
    $turn = "-"
    $reply = "-"
    if ($users.Count -gt 0) {
        $line = $users[$users.Count - 1]
        $text = $line -replace ".*User transcript:\s*", ""
        if ($text.Length -gt 34) { $text = $text.Substring(0, 34) + "…" }
        $turn = $line.Substring(0, 19) + "  「" + $text + "」"
    }
    if ($replies.Count -gt 0) {
        $reply = $replies[$replies.Count - 1].Substring(0, 19)
    }

    [pscustomobject]@{
        Time       = (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
        Watchdog   = $watchdog
        Agent      = $agent
        Microphone = $microphone
        MicOk      = $micOk
        Turn       = $turn
        Reply      = $reply
        Services   = @(
            @{ label = "智能断句 8765"; result = (Get-Health "http://127.0.0.1:8765") },
            @{ label = "本地识别 8766"; result = (Get-Health "http://127.0.0.1:8766") },
            @{ label = "监控后台 8790"; result = (Get-Health "http://127.0.0.1:8790" "/api/overview") }
        )
    }
}

function Show-Snapshot {
    $s = Get-Snapshot
    Write-Host ""
    Write-Host ("DSH Voice 状态   " + $s.Time) -ForegroundColor Cyan
    Write-Host ("-" * 60) -ForegroundColor DarkGray

    if ($s.Watchdog.Count -gt 0) {
        $pids = ($s.Watchdog | ForEach-Object { $_.ProcessId }) -join ", "
        Write-Host ("  常驻看护     OK  运行中  PID " + $pids) -ForegroundColor Green
    }
    else {
        Write-Host "  常驻看护     --  没在跑" -ForegroundColor Red
    }

    if ($s.Agent.Count -gt 0) {
        $pids = ($s.Agent | ForEach-Object { $_.ProcessId }) -join ", "
        Write-Host ("  语音进程     OK  运行中  PID " + $pids) -ForegroundColor Green
    }
    else {
        Write-Host "  语音进程     --  没在跑" -ForegroundColor Red
    }

    foreach ($svc in $s.Services) {
        if ($svc.result.ok) {
            Write-Host ("  " + $svc.label + "   OK  " + $svc.result.text) -ForegroundColor Green
        }
        else {
            Write-Host ("  " + $svc.label + "   --  " + $svc.result.text) -ForegroundColor Red
        }
    }

    Write-Host ("-" * 60) -ForegroundColor DarkGray
    if ($s.MicOk) {
        Write-Host ("  麦克风       OK  " + $s.Microphone) -ForegroundColor Green
    }
    else {
        Write-Host ("  麦克风       !!  " + $s.Microphone) -ForegroundColor Yellow
    }
    Write-Host ("  最近一句     " + $s.Turn)
    Write-Host ("  最近回应     " + $s.Reply)
    Write-Host ("-" * 60) -ForegroundColor DarkGray
    Write-Host "  退出      .\scripts\stop-background.ps1"
    Write-Host "  看窗口    .\scripts\run.ps1 run        (前台运行，Ctrl+C 退出)"
    Write-Host "  日志      data\logs\dsh-voice.err.log"
    Write-Host ""
}

if ($Watch) {
    while ($true) {
        Clear-Host
        Show-Snapshot
        Write-Host ("  每 " + $IntervalSeconds + " 秒刷新；Ctrl+C 只关这个窗口，不会停掉 agent") -ForegroundColor DarkGray
        Start-Sleep -Seconds $IntervalSeconds
    }
}
else {
    Show-Snapshot
}
