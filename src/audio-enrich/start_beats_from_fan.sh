#!/bin/bash
# Start the fan-derived beats writer (level/speech/f0 -> /dev/shm/iris-audio/beats.json). Safe to re-run.
# Built 2026-11-27, call e478032b. Stop: touch state/BEATS_STOP (exits within ~5 s).
set -e
JOB=/workspace/iris/jobs/audio-enrich; STATE=$JOB/state; LOG=$JOB/logs/beats_from_fan.log; PIDF=$STATE/beats_from_fan.pid; STOP=$STATE/BEATS_STOP
rm -f "$STOP"
if [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF" 2>/dev/null)" 2>/dev/null; then echo "beats_from_fan already running (pid $(cat "$PIDF"))"; exit 0; fi
cd "$JOB"
# 2026-11-28: venv-keep (non-dot, survives box refreshes); never fall back to the system python.
PY="$JOB/venv-keep/bin/python"
if ! "$PY" -B -c "import numpy" 2>/dev/null; then echo "refused: $PY missing or broken; audio supervisor venv_guard rebuilds it"; exit 1; fi
setsid nohup "$PY" -B beats_from_fan.py run --stop-file "$STOP" >> "$LOG" 2>&1 &
echo $! > "$PIDF"; sleep 1
kill -0 "$(cat "$PIDF")" 2>/dev/null && echo "started pid $(cat "$PIDF")" || { echo failed; exit 1; }
