$ErrorActionPreference = "Stop"

$ruleName = "DSH Voice ESP32 Gateway"
$existing = Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
if ($null -eq $existing) {
    New-NetFirewallRule `
        -DisplayName $ruleName `
        -Direction Inbound `
        -Protocol TCP `
        -LocalPort 8780 `
        -Action Allow `
        -Profile Private | Out-Null
    Write-Host "Created firewall rule: $ruleName"
}
else {
    Write-Host "Firewall rule already exists: $ruleName"
}

$vmCreator = Get-NetFirewallHyperVVMSetting |
    Select-Object -First 1 -ExpandProperty VMCreatorId
if ($null -eq $vmCreator) {
    Write-Host "No Hyper-V firewall creator found; skipped WSL-specific rule."
    exit 0
}

$hyperVExisting = Get-NetFirewallHyperVRule `
    -DisplayName $ruleName `
    -ErrorAction SilentlyContinue
if ($null -eq $hyperVExisting) {
    New-NetFirewallHyperVRule `
        -DisplayName $ruleName `
        -VMCreatorId $vmCreator `
        -Direction Inbound `
        -Protocol TCP `
        -LocalPorts "8780" `
        -Action Allow `
        -Enabled True `
        -Profiles Private | Out-Null
    Write-Host "Created WSL Hyper-V firewall rule: $ruleName"
}
else {
    Write-Host "WSL Hyper-V firewall rule already exists: $ruleName"
}
