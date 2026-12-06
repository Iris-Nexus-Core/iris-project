# Undo for install_iris_capture.ps1: stops and removes the IrisOwnedCapture task. Leaves this folder in place.
$ErrorActionPreference = "Continue"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
New-Item -ItemType File -Path (Join-Path $Here "STOP") -Force | Out-Null
Start-Sleep -Seconds 2
if (Get-ScheduledTask -TaskName "IrisOwnedCapture" -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName "IrisOwnedCapture"
    Unregister-ScheduledTask -TaskName "IrisOwnedCapture" -Confirm:$false
    Write-Host "IrisOwnedCapture task removed"
}
Remove-Item (Join-Path $Here "STOP") -ErrorAction SilentlyContinue
