param(
    [int]$Port = 8791,
    [switch]$Build,
    [switch]$Open
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$jar = Join-Path $Root "console\backend\target\console.jar"
$dist = Join-Path $Root "console\frontend\dist\index.html"

if ($Build -or -not (Test-Path -LiteralPath $jar) -or -not (Test-Path -LiteralPath $dist)) {
    Write-Host "Building console…"
    if (-not (Test-Path -LiteralPath $dist)) {
        Push-Location (Join-Path $Root "console\frontend")
        try {
            if (-not (Test-Path -LiteralPath "node_modules")) {
                npm install --no-audit --no-fund
            }
            npm run build
        } finally {
            Pop-Location
        }
    }
    Push-Location (Join-Path $Root "console\backend")
    try {
        mvn -q -B -DskipTests package
    } finally {
        Pop-Location
    }
}

$url = "http://127.0.0.1:$Port"
Write-Host "DSH Voice 控制台: $url"
Write-Host "只读访问 data/ 下的数据库与日志；按 Ctrl+C 停止。"
if ($Open) {
    Start-Process $url | Out-Null
}

& java -jar $jar --server.port=$Port
exit $LASTEXITCODE
