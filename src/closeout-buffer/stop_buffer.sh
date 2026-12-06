#!/usr/bin/env bash
# Stop the watcher for a call. Does not seal and does not delete the buffer.
# Usage: stop_buffer.sh [call8]   (defaults to run/current_call)
set -euo pipefail

JOB="/workspace/iris/jobs/closeout-buffer"
cd "$JOB"

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  echo "Usage: $0 [call8]" >&2
  exit 2
fi

if [[ "${1:-}" != "" ]]; then
  CALL="$(python3 - <<PY
import sys
sys.path.insert(0, "$JOB")
import icb_lib as icb
print(icb.normalize_call_id("$1"))
PY
)"
elif [[ -f "$JOB/run/current_call" ]]; then
  CALL="$(tr -d '[:space:]' < "$JOB/run/current_call")"
else
  echo "no call id given and no current_call file" >&2
  exit 2
fi

PIDF="$JOB/run/${CALL}.pid"
STOPF="/workspace/iris/ai-memory/closeout-buffer/${CALL}/STOP"

if [[ ! -f "$PIDF" ]]; then
  echo "no pid file for $CALL (already stopped?)"
  if [[ -f "$JOB/run/current_call" ]] && [[ "$(tr -d '[:space:]' < "$JOB/run/current_call")" == "$CALL" ]]; then
    rm -f "$JOB/run/current_call"
  fi
  exit 0
fi

PID="$(tr -d '[:space:]' < "$PIDF")"
if [[ ! "$PID" =~ ^[0-9]+$ ]]; then
  echo "bad pid file $PIDF" >&2
  exit 1
fi

# polite stop flag, then SIGTERM, then SIGKILL
mkdir -p "$(dirname "$STOPF")"
touch "$STOPF" 2>/dev/null || true
if kill -0 "$PID" 2>/dev/null; then
  kill -TERM "$PID" 2>/dev/null || true
  for i in 1 2 3 4 5 6 7 8 9 10; do
    if ! kill -0 "$PID" 2>/dev/null; then
      break
    fi
    sleep 0.2
  done
  if kill -0 "$PID" 2>/dev/null; then
    kill -KILL "$PID" 2>/dev/null || true
    sleep 0.1
  fi
fi

rm -f "$PIDF"
if [[ -f "$JOB/run/current_call" ]] && [[ "$(tr -d '[:space:]' < "$JOB/run/current_call")" == "$CALL" ]]; then
  rm -f "$JOB/run/current_call"
fi
rm -f "$STOPF"
echo "stopped watcher for $CALL (pid $PID). buffer left in place for seal:"
echo "  /workspace/iris/ai-memory/closeout-buffer/$CALL/"
echo "  seal: $JOB/seal_buffer.sh $CALL"
