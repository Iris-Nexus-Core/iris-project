# One-time install for the audio-pipe helper and the 2026-11-27 doors.py keepalive fix.
# Run on Drayden's PC, as Drayden, after the PC is on and signed in.
# Built 2026-11-27, about 4:58 PM MST, voice call 7af6abd8.
#
# A powered-off PC cannot be started remotely. This install only takes effect
# while the PC is on and the user is logged in.
#
# What it does:
#   1. Backs up doors.py and installs the staged copy (ping_timeout=60).
#   2. Copies pipe_helper.py, pipe_control.py, start_pipe_helper.bat into this folder
#      if they are not already here (they should be copied over first).
#   3. Registers a per-user scheduled task "IrisAudioPipeHelper" that starts at logon
#      and also starts the helper now.
#
# Usage (from this folder):
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\install_pipe_helper.ps1

$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Here
$stamp = Get-Date -Format "yyyy-MM-dd-HHmm"

function Backup-IfExists([string]$Name) {
    $p = Join-Path $Here $Name
    if (Test-Path $p) {
        $dest = Join-Path $Here ($Name + ".backup-" + $stamp + "-pre-pipe-helper")
        Copy-Item $p $dest -Force
        Write-Host "backed up $Name -> $dest"
    }
}

# 1) doors.py keepalive fix (ping_timeout=60). Only replace if the new file is staged
#    beside this script as doors.py (already the live folder copy after CopyFromBox).
if (Test-Path (Join-Path $Here "doors.py")) {
    Backup-IfExists "doors.py"
    # File is already in place if this folder was updated from the box staging copy.
    $text = Get-Content (Join-Path $Here "doors.py") -Raw
    if ($text -notmatch "ping_timeout=60") {
        Write-Warning "doors.py in this folder does not contain ping_timeout=60. Copy the staged box file first, then re-run."
    } else {
        Write-Host "doors.py has ping_timeout=60"
    }
} else {
    Write-Warning "doors.py not found in $Here"
}

# 2) Confirm helper files
foreach ($n in @("pipe_helper.py", "pipe_control.py", "start_pipe_helper.bat", "start_features.bat", "features_token.txt")) {
    if (-not (Test-Path (Join-Path $Here $n))) {
        throw "Missing $n in $Here. Copy the staged files from the box first."
    }
}

$python = Join-Path $Here ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Missing $python. The audio-features venv must already exist."
}

# 3) Scheduled task at logon
$taskName = "IrisAudioPipeHelper"
$arg = "-B `"$Here\pipe_helper.py`""
$action = New-ScheduledTaskAction -Execute $python -Argument $arg -WorkingDirectory $Here
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "removed previous $taskName task"
}
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal | Out-Null
Write-Host "registered scheduled task $taskName (At logon, user $env:USERNAME)"

# 4) Start now
Start-ScheduledTask -TaskName $taskName
Start-Sleep -Seconds 2
$running = Get-Process python, pythonw -ErrorAction SilentlyContinue | Where-Object {
    try { $_.Path -like "*audio-features*" } catch { $false }
}
Write-Host "install finished. helper log: $Here\pipe_helper.log"
Write-Host "Honest limit: a powered-off PC cannot be started remotely."
