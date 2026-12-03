$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$StartBackground = Join-Path $PSScriptRoot "start-background.ps1"
$TaskName = "DSH Voice Agent"
$PowerShell = (Get-Command powershell.exe -ErrorAction Stop).Source
$UserId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$StartBackground`""

$action = New-ScheduledTaskAction `
    -Execute $PowerShell `
    -Argument $Arguments `
    -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $UserId
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal `
    -UserId $UserId `
    -LogonType Interactive `
    -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description "Start the DSH Voice watchdog after Windows logon." `
    -Force | Out-Null

Write-Output "Installed startup task: $TaskName"
