$ErrorActionPreference = "Stop"

$listenPort = 8780
$wslIp = ((wsl.exe -d Ubuntu-24.04 -e hostname -I) -split '\s+' | Where-Object { $_ -match '^\d+\.\d+\.\d+\.\d+$' } | Select-Object -First 1)
if (-not $wslIp) {
    throw "Could not determine WSL Ubuntu-24.04 IPv4 address."
}
$connectAddress = $wslIp
$connectPort = 8780

# Keep the LAN-facing port stable even when WSL networking is in NAT mode.
netsh interface portproxy delete v4tov4 `
    listenaddress=0.0.0.0 `
    listenport=$listenPort 2>$null | Out-Null
netsh interface portproxy add v4tov4 `
    listenaddress=0.0.0.0 `
    listenport=$listenPort `
    connectaddress=$connectAddress `
    connectport=$connectPort
netsh interface portproxy show v4tov4
