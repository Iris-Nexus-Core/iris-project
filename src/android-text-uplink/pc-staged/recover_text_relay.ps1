<#
Text-uplink (Android stage 1) PC relay recovery. Windows PowerShell 5.1 compatible. ASCII only.
Run the BOX script first (box/recover_box_side.sh), then this. See RECOVERY.md on the box.

  recover_text_relay.ps1 -Check   report only, change nothing
  recover_text_relay.ps1          if the relay is healthy: report and exit; if stale/down: restart it
  recover_text_relay.ps1 -Force   restart even if healthy (use after a box reset, or when the box
                                  receiver gave up after 120 s: the restart re-announces, and the
                                  box watcher starts a fresh receiver)

Healthy = PID in relay.pid is alive and runs pc_relay.py, it owns the 127.0.0.1:8778 listener,
a cloudflared whose command line contains 127.0.0.1:8778 is alive, and the tunnel answers from the
internet (a GET to an unknown path must return the relay's own 404; this is not logged or counted).

Restart: write STOP, wait up to 20 s, then kill ONLY the relay PID from relay.pid and ONLY
cloudflared processes whose command line contains 127.0.0.1:8778 (the audio pipe's cloudflared on
8767, capture_call.py and IrisCall are never touched), remove stale relay.pid/STOP, call
start_text_relay.bat, wait up to 45 s for "sealed start announced", print the new status lines.
Never prints the tunnel URL or tokens. Installs nothing. Registers no autostart/task/service.
Timestamps: fixed Arizona time, UTC-7, no DST (no tz database lookup).
Exit codes: 0 healthy and box receiver connected; 3 relay healthy but box receiver not connected;
2 (-Check) relay not healthy; 1 recovery failed.
#>
param([switch]$Check, [switch]$Force)
$ErrorActionPreference = 'Stop'
$Dir = $PSScriptRoot
$Port = 8778
$Log = Join-Path $Dir 'relay_status.log'
$PidFile = Join-Path $Dir 'relay.pid'
$StopFile = Join-Path $Dir 'STOP'
$UrlFile = Join-Path $Dir 'text_tunnel_url.txt'

function Ts { [DateTime]::UtcNow.AddHours(-7).ToString('yyyy-MM-ddTHH:mm:ss') + '-07:00' }
function Say([string]$m) { Write-Output ("{0}  {1}" -f (Ts), $m) }
function Redact([string]$s) {
    $s = $s -replace '[A-Za-z0-9-]+\.trycloudflare\.com', '<tunnel>'
    $s -replace 'tunnel up: .*?\(', 'tunnel up: <hidden> ('
}
function Read-LogLines {
    if (Test-Path $Log) { return @(Get-Content -LiteralPath $Log -Encoding UTF8) } else { return @() }
}
function Get-RelayProc {
    if (-not (Test-Path $PidFile)) { return $null }
    $raw = (Get-Content -LiteralPath $PidFile -Raw).Trim()
    if ($raw -notmatch '^\d+$') { return $null }
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$raw" -ErrorAction SilentlyContinue
    if ($p -and $p.CommandLine -like '*pc_relay.py*') { return $p }
    return $null
}
function Get-TextCloudflared {
    @(Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -like "*127.0.0.1:$Port*" })
}
function Get-Listener {
    @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}
function Test-Tunnel {
    if (-not (Test-Path $UrlFile)) { return 'no text_tunnel_url.txt' }
    $u = (Get-Content -LiteralPath $UrlFile -Raw).Trim() -replace '^wss://', 'https://'
    if ($u -notmatch '^https://') { return 'tunnel URL file unreadable' }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try {
        $null = Invoke-WebRequest -Uri ($u.TrimEnd('/') + '/recovery-check') -UseBasicParsing -TimeoutSec 15
        return 'unexpected 200'
    } catch [System.Net.WebException] {
        $r = $_.Exception.Response
        if ($r -and [int]$r.StatusCode -eq 404) { return 'OK' }
        if ($r) { return "HTTP $([int]$r.StatusCode)" }
        return $_.Exception.Status.ToString()
    } catch { return $_.Exception.GetType().Name }
}
function Get-LogState([string[]]$lines) {
    $start = -1
    for ($i = $lines.Count - 1; $i -ge 0; $i--) { if ($lines[$i] -like '*relay serving on*') { $start = $i; break } }
    $st = @{ ServingSince = $null; Announced = $false; Box = 'never connected since start'; Stopped = $false }
    if ($start -lt 0) { return $st }
    $st.ServingSince = $lines[$start].Substring(0, [Math]::Min(29, $lines[$start].Length))
    for ($i = $start; $i -lt $lines.Count; $i++) {
        $l = $lines[$i]
        if ($l -like '*sealed start announced to the box topic*') { $st.Announced = $true }
        if ($l -like '*box receiver connected*') { $st.Box = 'connected (' + $l.Substring(0, 29) + ')' }
        if ($l -like '*box receiver disconnected*') { $st.Box = 'disconnected (' + $l.Substring(0, 29) + ')' }
        if ($l -like '*STOP file found*') { $st.Stopped = $true }
    }
    return $st
}

Say ("text-uplink PC relay recovery ({0})" -f $(if ($Check) { 'check only' } elseif ($Force) { 'force restart' } else { 'recover' }))

# ---------- status ----------
$relay = Get-RelayProc
$cfs = @(Get-TextCloudflared)
$lis = @(Get-Listener)
$lines = @(Read-LogLines)
$state = Get-LogState $lines
$relayOk = [bool]$relay
$portOk = $relayOk -and (@($lis | Where-Object { $_.OwningProcess -eq $relay.ProcessId }).Count -gt 0)
$cfOk = $cfs.Count -ge 1
$tun = if ($relayOk -and $cfOk) { Test-Tunnel } else { 'skipped' }
$healthy = $relayOk -and $portOk -and $cfOk -and ($tun -eq 'OK') -and (-not $state.Stopped)
$boxOk = $state.Box -like 'connected*'

Say ("relay process : {0}" -f $(if ($relayOk) { "alive (pid $($relay.ProcessId))" } else { 'NOT running (relay.pid missing/stale)' }))
Say ("port $Port     : {0}" -f $(if ($portOk) { 'listening (owned by the relay)' } elseif ($lis.Count) { "listening by pid $(($lis | Select-Object -First 1).OwningProcess), NOT the relay" } else { 'not listening' }))
Say ("cloudflared   : {0}" -f $(if ($cfOk) { "alive for $Port (pid $(($cfs | ForEach-Object { $_.ProcessId }) -join ','))" } else { "none for $Port" }))
Say ("tunnel check  : $tun")
Say ("status log    : serving since $($state.ServingSince); sealed box announcement: $(if ($state.Announced) {'yes'} else {'no'}); box receiver: $($state.Box)")

if ($Check) {
    if ($healthy -and $boxOk) { Say 'RESULT: healthy; box receiver connected. Changed nothing.'; exit 0 }
    if ($healthy) { Say 'RESULT: relay healthy but the box receiver is NOT connected. Run the box script, then this with -Force. Changed nothing.'; exit 3 }
    Say 'RESULT: NOT healthy. Run the box script first, then this without -Check. Changed nothing.'; exit 2
}
if ($healthy -and -not $Force) {
    if ($boxOk) { Say 'RESULT: healthy; box receiver connected. Nothing restarted (use -Force to restart anyway).'; exit 0 }
    Say 'RESULT: relay healthy but the box receiver is NOT connected (box reset, or it gave up after 120 s).'
    Say '        Run box/recover_box_side.sh on the box, then: recover_text_relay.bat -Force'
    exit 3
}

# ---------- stop what is left, only our own processes ----------
if ($relayOk) {
    Say "writing STOP for relay pid $($relay.ProcessId)"
    Set-Content -LiteralPath $StopFile -Value 'stop' -Encoding ASCII
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline -and (Get-Process -Id $relay.ProcessId -ErrorAction SilentlyContinue)) { Start-Sleep -Milliseconds 500 }
    if (Get-Process -Id $relay.ProcessId -ErrorAction SilentlyContinue) {
        Stop-Process -Id $relay.ProcessId -Force
        Say "relay did not exit in 20 s; killed pid $($relay.ProcessId)"
    } else { Say 'relay exited cleanly' }
}
Start-Sleep -Seconds 2
foreach ($c in @(Get-TextCloudflared)) {
    Stop-Process -Id $c.ProcessId -Force -ErrorAction SilentlyContinue
    Say "stopped leftover cloudflared pid $($c.ProcessId) (127.0.0.1:$Port only)"
}
Start-Sleep -Seconds 1
$lis = @(Get-Listener)
if ($lis.Count) {
    Say "ABORT: port $Port is still held by pid $(($lis | Select-Object -First 1).OwningProcess), which is not ours to kill. Nothing started."
    exit 1
}
foreach ($f in @($PidFile, $StopFile)) { if (Test-Path $f) { Remove-Item -LiteralPath $f -Force; Say "removed stale $(Split-Path $f -Leaf)" } }

# ---------- start ----------
$before = @(Read-LogLines).Count
Say 'starting start_text_relay.bat'
& cmd.exe /c "`"$(Join-Path $Dir 'start_text_relay.bat')`"" | Out-Null
$deadline = (Get-Date).AddSeconds(45)
$announced = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 1
    $new = @(Read-LogLines | Select-Object -Skip $before)
    if ($new -match 'sealed start announced to the box topic') { $announced = $true; break }
}
if ($announced) {
    $deadline = (Get-Date).AddSeconds(15)     # give the box watcher time to connect a receiver
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 1
        if (@(Read-LogLines | Select-Object -Skip $before) -match 'box receiver connected') { break }
    }
}
$new = @(Read-LogLines | Select-Object -Skip $before)
Say 'new relay_status.log lines:'
foreach ($l in $new) { Write-Output ('    ' + (Redact $l)) }
$relay = Get-RelayProc
if (-not $announced) { Say "RESULT: FAILED: no 'sealed start announced' within 45 s (relay pid: $(if ($relay) {$relay.ProcessId} else {'none'})). See cloudflared_text.log."; exit 1 }
if ($new -match 'box receiver connected') { Say "RESULT: relay restarted (pid $($relay.ProcessId)), announced, box receiver connected."; exit 0 }
Say "RESULT: relay restarted (pid $($relay.ProcessId)) and announced, but no box receiver yet. Run box/recover_box_side.sh on the box, then this with -Force."
exit 3
