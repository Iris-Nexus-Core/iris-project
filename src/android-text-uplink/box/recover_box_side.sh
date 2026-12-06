#!/usr/bin/env bash
# Text-uplink (Android stage 1) BOX-SIDE recovery. Run this FIRST, then the PC script
# (pc-staged/recover_text_relay.bat on the PC). See ../RECOVERY.md.
#
# Order it protects: (1) box watcher listening -> (2) PC relay (re)started, posts sealed
# announcements -> (3) watcher starts the receiver from the sealed box message.
# The watcher only looks back 60 s when it starts and the box message is valid for 5 min,
# so the watcher must be up BEFORE the PC relay (re)announces.
#
# Idempotent. What it does:
#   - WATCHER_OFF or RECEIVER_OFF present  -> reports it and exits 2. It NEVER deletes an
#     off switch (those mean someone chose "off"; remove it by hand if you want it running).
#   - watcher already running (pid file + cmdline check, or a matching process) -> leaves it.
#   - watcher not running -> starts box/text_watcher.py with nohup (log box/text_watcher.log,
#     it writes its own box/text_watcher.pid).
#   - receiver: kills one ONLY if it is clearly dead: process alive but its own log's last line
#     says it is exiting (gave up / bye / RECEIVER_OFF). Never kills a retrying or connected one.
#   - reports whether a receiver is connected; if not (e.g. "gave up after 120 s" after the PC
#     slept or the relay died without a clean stop), it tells you to run the PC script with
#     -Force, which re-announces; the watcher then starts a fresh receiver by itself.
# --check : report only, change nothing.
# Exit codes: 0 watcher up and receiver connected; 3 watcher up but no connected receiver
# (run PC script, with -Force if the relay is otherwise healthy); 2 off switch present; 1 error.
# Never prints the token, the tunnel URL, or receiver command lines. Installs nothing.
# Registers no autostart (standing design choice).
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
PY=/usr/bin/python3
CHECK=0
case "${1:-}" in
  --check) CHECK=1 ;;
  "") ;;
  -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
  *) echo "usage: $0 [--check]" >&2; exit 1 ;;
esac

ts() { TZ=MST7 date '+%Y-%m-%dT%H:%M:%S-07:00'; }   # fixed Arizona time, UTC-7, no DST
say() { echo "$(ts)  $*"; }
# hide any trycloudflare host if a log line is ever echoed
redact() { sed -E 's/[a-z0-9-]+\.trycloudflare\.com/<tunnel>/g; s/relay at [^ ]+/relay at <hidden>/'; }

# is_proc PID SCRIPTNAME -> 0 if PID is alive and its cmdline runs SCRIPTNAME
is_proc() {
  local pid="$1" name="$2"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  [[ -r "/proc/$pid/cmdline" ]] || return 1
  tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q -- "$name"
}

# pids of every process whose cmdline runs SCRIPTNAME inside this folder
find_procs() {
  local name="$1" p
  for p in /proc/[0-9]*; do
    p="${p#/proc/}"
    if [[ -r "/proc/$p/cmdline" ]] && tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -q -- "box/$name"; then
      # same folder? (cwd is ROOT for both launch styles, or the path is absolute)
      if [[ "$(readlink "/proc/$p/cwd" 2>/dev/null)" == "$ROOT" ]] || tr '\0' ' ' < "/proc/$p/cmdline" | grep -q -- "$HERE/$name"; then
        echo "$p"
      fi
    fi
  done
}

say "text-uplink box recovery ($([[ $CHECK -eq 1 ]] && echo 'check only' || echo 'recover'))"
rc=0

# ---- off switches: report, never delete ----
for f in WATCHER_OFF RECEIVER_OFF; do
  if [[ -e "$HERE/$f" ]]; then
    say "STOP: box/$f exists (set $(TZ=MST7 date -r "$HERE/$f" '+%Y-%m-%d %H:%M -07:00')). It means 'keep this off'."
    say "      Not removing it. If Drayden wants the link running: rm '$HERE/$f' and run this again."
    rc=2
  fi
done
[[ $rc -eq 2 ]] && exit 2

# ---- (1) watcher ----
wpid="$(cat "$HERE/text_watcher.pid" 2>/dev/null || true)"
if is_proc "$wpid" text_watcher.py; then
  say "watcher: running (pid $wpid); left alone"
else
  others="$(find_procs text_watcher.py | tr '\n' ' ')"
  if [[ -n "${others// /}" ]]; then
    say "watcher: running (pid ${others% }) but box/text_watcher.pid is stale; left alone"
    wpid="${others%% *}"
  elif [[ $CHECK -eq 1 ]]; then
    say "watcher: NOT running (would start box/text_watcher.py)"
    wpid=""
  else
    [[ -n "$wpid" ]] && say "watcher: stale pid file (pid $wpid not a watcher); starting a new watcher"
    cd "$ROOT" || exit 1
    nohup setsid "$PY" -u box/text_watcher.py >> "$HERE/text_watcher.log" 2>&1 < /dev/null &
    disown || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      sleep 0.5
      wpid="$(cat "$HERE/text_watcher.pid" 2>/dev/null || true)"
      is_proc "$wpid" text_watcher.py && grep -q "text watcher up" <(tail -n 3 "$HERE/text_watcher.log") && break
    done
    if is_proc "$wpid" text_watcher.py; then
      say "watcher: STARTED (pid $wpid); now listening for the PC relay's sealed announcement"
    else
      say "watcher: FAILED to start; last log lines:"
      tail -n 5 "$HERE/text_watcher.log" | redact
      exit 1
    fi
  fi
fi

# ---- (3) receiver(s) ----
connected=0
mapfile -t rpids < <(find_procs text_receiver.py)
if [[ ${#rpids[@]} -eq 0 ]]; then
  say "receiver: none running"
fi
for rp in "${rpids[@]}"; do
  # the watcher-launched receiver logs to box/text_receiver-<session>.log; find the one it holds open
  rlog="$(readlink "/proc/$rp/fd/1" 2>/dev/null || true)"
  last="$( [[ -f "$rlog" ]] && tail -n 1 "$rlog" || true)"
  lastconn="$( [[ -f "$rlog" ]] && grep -E 'connected out|connect failed|exiting' "$rlog" | tail -n 1 || true)"
  if grep -qE 'exiting' <<<"$last"; then
    if [[ $CHECK -eq 1 ]]; then
      say "receiver pid $rp: log says it exited but the process is still alive (would kill it)"
    else
      kill "$rp" 2>/dev/null && say "receiver pid $rp: clearly dead (log says exiting, process lingered); killed"
    fi
  elif grep -q 'connected out' <<<"$lastconn"; then
    say "receiver pid $rp: connected to the PC relay (since ${lastconn%%  *})"
    connected=1
  else
    say "receiver pid $rp: running but NOT connected (retrying; with --exit-when-done it gives up after 120 s)"
  fi
done

# last give-up, if any, so the 120 s gap is visible
newest="$(ls -t "$HERE"/text_receiver-*.log 2>/dev/null | head -n 1)"
if [[ $connected -eq 0 && -n "$newest" ]] && tail -n 1 "$newest" | grep -q 'no connection for'; then
  say "receiver: the last one gave up ($(tail -n 1 "$newest" | cut -c1-29)): no connection for 120 s."
fi

if [[ $connected -eq 1 ]]; then
  say "RESULT: OK. Watcher up, receiver connected. Nothing else to do."
  exit 0
fi
if [[ -z "$wpid" ]]; then
  say "RESULT: watcher not running (check mode). Run without --check, then the PC script."
  exit 3
fi
say "RESULT: watcher up, no connected receiver. NEXT: on the PC run recover_text_relay.bat"
say "        (add -Force if it reports the relay healthy). Its fresh sealed announcement makes"
say "        the watcher start a new receiver within a few seconds. Then run this with --check."
exit 3
