param(
    [int]$RelayPort = 8782,
    [switch]$ProbeOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Adb = Join-Path $Root ".tools\platform-tools\adb.exe"
if (-not (Test-Path $Adb)) { throw "adb not found at $Adb" }

function Get-Token {
    $wslTok = (wsl.exe -d Ubuntu-24.04 --user dsh -e bash -lc "grep '^DSH_ESP32_TOKEN=' /home/dsh/dsh-voice/.env 2>/dev/null | cut -d= -f2-" 2>$null)
    if ($wslTok) { return $wslTok.Trim() }
    if (Test-Path ".env") {
        $line = Select-String -Path ".env" -Pattern "^DSH_ESP32_TOKEN=" | Select-Object -First 1
        if ($line) { return ($line.Line -replace "^DSH_ESP32_TOKEN=", "").Trim() }
    }
    return ""
}

Write-Host "=== ADB devices ==="
& $Adb start-server 2>$null | Out-Null
$devices = & $Adb devices
$devices | ForEach-Object { Write-Host "  $_" }

$state = (& $Adb devices) | Select-String "^\S+\s+(device|offline|unauthorized)$" | Select-Object -First 1
if (-not $state) {
    Write-Host ""
    Write-Host "手机还没被 ADB 识别。请在手机上做这 3 步：" -ForegroundColor Yellow
    Write-Host "  1) 解锁手机，USB 连接方式选「传输文件 / MTP」（不要选「仅充电」）"
    Write-Host "  2) 设置 → 关于手机 → 连点「版本号」7 次开启开发者选项"
    Write-Host "  3) 设置 → 系统 → 开发者选项 → 打开「USB 调试」；弹窗「是否允许 USB 调试」点「允许」"
    exit 2
}

if ($state -match "unauthorized") {
    Write-Host ""
    Write-Host "手机已连接但未授权：请在手机屏幕上点「允许 USB 调试」。" -ForegroundColor Yellow
    exit 3
}
if ($state -match "offline") {
    Write-Host ""
    Write-Host "手机处于 offline：请把 USB 模式切到「传输文件 / MTP」，然后重新插拔数据线。" -ForegroundColor Yellow
    exit 4
}

$serial = ($state -split "\s+")[0]
Write-Host "已授权设备: $serial" -ForegroundColor Green
if ($ProbeOnly) { exit 0 }

# Ensure relay is reachable on the host.
$relayUp = $false
try {
    $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 -Uri "http://127.0.0.1:$RelayPort/health"
    $relayUp = ($r.StatusCode -eq 200)
} catch { $relayUp = $false }
if (-not $relayUp) {
    Write-Host "启动网关中继 127.0.0.1:$RelayPort -> WSL 网关 ..." -ForegroundColor Cyan
    Start-Process -FilePath ".\.venv\Scripts\python.exe" `
        -ArgumentList "services\gateway_relay.py $RelayPort 8780" `
        -WorkingDirectory $Root -WindowStyle Hidden
    Start-Sleep -Seconds 2
}

Write-Host "配置 adb reverse tcp:$RelayPort ..." -ForegroundColor Cyan
& $Adb -s $serial reverse --remove-all 2>$null | Out-Null
& $Adb -s $serial reverse "tcp:$RelayPort" "tcp:$RelayPort"
& $Adb -s $serial reverse --list

$token = Get-Token
$url = "http://localhost:$RelayPort/xiaozhi/companion"
if ($token) { $url += "?token=$token" }

Write-Host ""
Write-Host "=== 打开这个地址（手机浏览器 / 添加到主屏幕）===" -ForegroundColor Green
Write-Host $url -ForegroundColor White
Write-Host ""
Write-Host "提示：localhost 属于安全上下文，麦克风和摄像头无需证书即可使用。"
Write-Host "想直接帮你在手机上打开，执行："
Write-Host "  & `"$Adb`" -s $serial shell am start -a android.intent.action.VIEW -d `"$url`""

if ($token) {
    & $Adb -s $serial shell am start -a android.intent.action.VIEW -d $url 2>$null | Out-Null
    Write-Host "已尝试在手机上直接打开。" -ForegroundColor Green
}
