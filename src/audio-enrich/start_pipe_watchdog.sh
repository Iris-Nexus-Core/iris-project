#!/bin/bash
# Start the audio-pipe watchdog in the background. Safe to re-run: refuses if already running.
# Built 2026-11-27, call 7af6abd8.
set -e
JOB=/workspace/iris/jobs/audio-enrich
STATE=$JOB/state
LOG=$JOB/logs/watchdog.log
PIDF=$STATE/watchdog.pid
STOP=$STATE/WATCHDOG_STOP
mkdir -p "$STATE" "$JOB/logs"
rm -f "$STOP"
if [ -f "$PIDF" ]; then
  pid=$(cat "$PIDF" 2>/dev/null || true)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    echo "pipe_watchdog already running (pid $pid)"
    exit 0
  fi
fi
cd "$JOB"
nohup python3 -B pipe_watchdog.py run --stop-file "$STOP" >> "$LOG" 2>&1 &
echo $! > "$PIDF"
sleep 0.2
if kill -0 "$(cat "$PIDF")" 2>/dev/null; then
  echo "pipe_watchdog started (pid $(cat "$PIDF")); log $LOG"
else
  echo "pipe_watchdog failed to start; see $LOG"
  exit 1
fi
