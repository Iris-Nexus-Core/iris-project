# Apply the audio-supervisor PC changes (staged 2026-11-27, call 488d4e67). Refuses while a call is open.
#   1. pipe_helper.py  : ntfy channel hardening (silent-stream detection -> short polls, backoff, heartbeat file,
#                        quota-aware status replies). Restart: HELPER_STOP -> old helper exits -> task restarts it.
#   2. pc_host.py      : ACCEPT_STALE_S 15 -> 45; seal posts on address change or every 6 h (was 20 min).
#                        Restart: state\STOP for both hosts -> the helper's duties start them again (tunnels untouched,
#                        so the public addresses do not change).
# Every replaced file is backed up beside itself with a timestamp first. Nothing is deleted.
# Rollback: copy the .backup-<stamp>-pre-supervisor files back and repeat the same restarts.
param([switch]$DryRun)
$ErrorActionPreference = "Stop"
$base  = "C:\Users\<PC_USER>\GrokBot-CallCapture"
$af    = "$base\audio-features"
$host_ = "$base\audio-cortex-host"
$stage = "$af\supervisor-stage"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
function Say($m) { $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') | $m"; $line; Add-Content "$stage\apply.log" $line }

if (Test-Path "$base\iris-capture\CALL_OPEN") { Say "REFUSED: iris-capture\CALL_OPEN exists (a call is open). Nothing changed."; exit 2 }
$cw = Get-Content "$host_\state\call_watch.json" -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json -ErrorAction SilentlyContinue
if ($cw -and $cw.call_open) { Say "REFUSED: helper call_watch says call_open=true. Nothing changed."; exit 2 }
foreach ($f in "pipe_helper.py","pc_host.py") { if (!(Test-Path "$stage\$f")) { Say "REFUSED: $stage\$f missing"; exit 3 } }
if ($DryRun) { Say "dry run: checks passed; would back up and replace pipe_helper.py and pc_host.py"; exit 0 }

Copy-Item "$af\pipe_helper.py"  "$af\pipe_helper.py.backup-$stamp-pre-supervisor"
Copy-Item "$host_\pc_host.py"   "$host_\pc_host.py.backup-$stamp-pre-supervisor"
Copy-Item "$stage\pipe_helper.py" "$af\pipe_helper.py" -Force
Copy-Item "$stage\pc_host.py"     "$host_\pc_host.py" -Force
Say "backed up (stamp $stamp) and replaced pipe_helper.py and pc_host.py"

# helper restart
$helperPids = @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" | ? { $_.CommandLine -match "pipe_helper\.py" } | % { $_.ProcessId })
Set-Content "$af\HELPER_STOP" "apply_supervisor_stage $stamp"
$t0 = Get-Date
while ((Get-Date) - $t0 -lt [TimeSpan]::FromSeconds(75)) {
  $alive = @($helperPids | ? { Get-Process -Id $_ -ErrorAction SilentlyContinue })
  if ($alive.Count -eq 0) { break }
  Start-Sleep 2
}
$alive = @($helperPids | ? { Get-Process -Id $_ -ErrorAction SilentlyContinue })
Remove-Item "$af\HELPER_STOP" -ErrorAction SilentlyContinue
if ($alive.Count -gt 0) { Say "WARNING: old helper still running after 75 s (pids $($alive -join ',')); HELPER_STOP removed; it will keep the old code" }
else { Say "old helper exited after $([int]((Get-Date)-$t0).TotalSeconds) s" }

# host restarts (tunnels untouched)
foreach ($d in "$host_\state","$host_\speaker\state") { New-Item -ItemType Directory -Force $d | Out-Null; Set-Content "$d\STOP" "stop" }
Start-Sleep 4
Start-ScheduledTask -TaskName "IrisAudioPipeHelper"
Say "STOP written for both hosts; scheduled task IrisAudioPipeHelper started"
$t0 = Get-Date
do {
  Start-Sleep 5
  $procs = Get-CimInstance Win32_Process -Filter "Name like 'python%'"
  $h  = @($procs | ? { $_.CommandLine -match "pipe_helper\.py" })
  $p0 = @($procs | ? { $_.CommandLine -match "pc_host\.py run --port 8790" })
  $p1 = @($procs | ? { $_.CommandLine -match "pc_host\.py run --port 8791" })
} while (((Get-Date) - $t0).TotalSeconds -lt 150 -and ($h.Count -lt 1 -or $p0.Count -lt 1 -or $p1.Count -lt 1))
Say "after $([int]((Get-Date)-$t0).TotalSeconds) s: helper=$($h.Count) host8790=$($p0.Count) host8791=$($p1.Count)"
