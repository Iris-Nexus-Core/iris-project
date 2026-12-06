# One-time install for OwnedAppCaptureSource.windows (Iris owned-app capture).
# Built 2026-11-27, about 6:00 PM MST, voice call 7af6abd8. STAGED: run only with Drayden's go, NOT during a live call.
#
# Runs as Drayden (<PC_USER>), NOT as the Iris account, and needs NO admin rights:
#   * WASAPI shared-mode mic capture and WASAPI loopback are user-level; no UAC, no service.
#   * The Iris account was tested 2026-11-27 5:40 PM: it authenticates, but UAC filters its token (Administrators
#     deny-only) without a consent click, and admin is not needed for any of this anyway. A per-user logon task under
#     <PC_USER> is silent, like IrisAudioPipeHelper. No UAC policy change, no stored password, no service as Iris.
#
# What it does (nothing else):
#   1. Creates .venv in this folder from the same Python the audio-features venv uses; installs requirements.txt
#      from the bundled wheels\ (no internet needed for Python 3.13), else from PyPI.
#   2. Runs the synthetic selftest (no devices, no network).
#   3. Registers the per-user logon task "IrisOwnedCapture" (pythonw.exe, Limited, restarts on failure) and starts it
#      unless -NoStart. The app then sits in standby: it opens no device until the box selects owned_app.windows.
#
# Usage (from this folder):  powershell -NoProfile -ExecutionPolicy Bypass -File .\install_iris_capture.ps1 [-NoStart]
param([switch]$NoStart, [switch]$NoTask)   # -NoTask (2026-11-27): the PC helper (IrisAudioPipeHelper) starts and keeps the app alive; no second task
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Here

foreach ($n in @("iris_capture_app.py", "iris_capture\app.py", "requirements.txt")) {
    if (-not (Test-Path (Join-Path $Here $n))) { throw "Missing $n in $Here" }
}
if (-not (Test-Path (Join-Path $Here "iris_capture_config.json"))) {
    Copy-Item (Join-Path $Here "iris_capture_config.example.json") (Join-Path $Here "iris_capture_config.json")
    Write-Host "created iris_capture_config.json from the example (ingest_url still null = links off)"
}

# 1) venv from the audio-features base Python (pyvenv.cfg 'home'), else the py launcher
$base = $null
$cfgPath = "C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\.venv\pyvenv.cfg"
if (Test-Path $cfgPath) {
    $homeLine = (Get-Content $cfgPath | Where-Object { $_ -match "^home\s*=" }) | Select-Object -First 1
    if ($homeLine) { $cand = Join-Path (($homeLine -split "=", 2)[1].Trim()) "python.exe"; if (Test-Path $cand) { $base = $cand } }
}
$venvPy = Join-Path $Here ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    if ($base) { & $base -m venv (Join-Path $Here ".venv") } else { & py -3 -m venv (Join-Path $Here ".venv") }
    if ($LASTEXITCODE -ne 0) { throw "venv creation failed" }
}
# offline first: wheels\ holds numpy, soundcard, cffi, pycparser, websockets for CPython 3.13 win_amd64
& $venvPy -m pip install --disable-pip-version-check -q --no-index --find-links (Join-Path $Here "wheels") -r (Join-Path $Here "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Host "offline wheels did not fit this Python; trying PyPI"
    & $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $Here "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
}

# 2) selftest
& $venvPy -B (Join-Path $Here "iris_capture_app.py") selftest
if ($LASTEXITCODE -ne 0) { throw "selftest failed" }

# 3) logon task
if ($NoTask) { Write-Host "-NoTask: no IrisOwnedCapture task registered; the PC helper starts the app"; Write-Host "status: $Here\status.json   log: $Here\iris_capture.log"; exit 0 }
$taskName = "IrisOwnedCapture"
$pyw = Join-Path $Here ".venv\Scripts\pythonw.exe"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "-B `"$Here\iris_capture_app.py`" run" -WorkingDirectory $Here
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "removed previous $taskName task"
}
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal | Out-Null
Write-Host "registered $taskName (at logon, user $env:USERNAME, Limited, no admin)"
if (-not $NoStart) { Start-ScheduledTask -TaskName $taskName; Write-Host "started (standby until the box selects owned_app.windows)" }
Write-Host "status: $Here\status.json   log: $Here\iris_capture.log   undo: uninstall_iris_capture.ps1"
