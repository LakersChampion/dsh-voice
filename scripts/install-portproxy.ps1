$ErrorActionPreference = "Stop"

$listenPort = 8780
$connectAddress = "127.0.0.1"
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
