#!/usr/bin/env bash
# Start the mechanical close-out buffer watcher for one call.
# Usage: start_buffer.sh <call8>
# Off the voice turn path. Does not touch the PC, IrisCall, epicenter, or HOT_START.
set -euo pipefail

JOB="/workspace/iris/jobs/closeout-buffer"
cd "$JOB"

if [[ "${1:-}" == "" || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  echo "Usage: $0 <call8>" >&2
  echo "  call8 is the 8-hex call id (a full uuid is also accepted)." >&2
  echo "  Starts a detached watcher for THAT call only. Stop any previous call first." >&2
  exit 2
fi

CALL="$(python3 - <<PY
import sys
sys.path.insert(0, "$JOB")
import icb_lib as icb
print(icb.normalize_call_id("$1"))
PY
)"

python3 - <<PY
import json, os, sys
from pathlib import Path
sys.path.insert(0, "$JOB")
import icb_lib as icb

cfg = icb.load_config()
call = "$CALL"
running = icb.find_running_watchers(cfg)
for other, pid in running:
    if other == call:
        print(f"already running: call {call} pid {pid}", file=sys.stderr)
        sys.exit(3)
    print(f"another watcher is still running: call {other} pid {pid}. stop it first:", file=sys.stderr)
    print(f"  {Path('$JOB')/'stop_buffer.sh'} {other}", file=sys.stderr)
    sys.exit(4)

buf = icb.CallBuffer(call, cfg)
if buf.is_sealed_on_disk():
    print(f"call {call} is already sealed; will not restart a watcher on it.", file=sys.stderr)
    sys.exit(5)
# open/resume (refuses last_call_closed / sealed)
buf.open_or_resume()
print("ready")
PY

RUN="$JOB/run"
LOGS="$JOB/logs"
mkdir -p "$RUN" "$LOGS"
LOG="$LOGS/watcher-${CALL}.log"
PIDF="$RUN/${CALL}.pid"
CUR="$RUN/current_call"

# detach: not connected to a voice turn, nohup + background
nohup python3 -u "$JOB/watcher.py" --call "$CALL" --config "$JOB/config.json" >>"$LOG" 2>&1 &
PID=$!
echo "$PID" > "$PIDF"
echo "$CALL" > "$CUR"
sleep 0.2
if ! kill -0 "$PID" 2>/dev/null; then
  echo "watcher failed to stay up; see $LOG" >&2
  rm -f "$PIDF"
  exit 1
fi

echo "started close-out buffer watcher"
echo "  call:     $CALL"
echo "  pid:      $PID"
echo "  pid file: $PIDF"
echo "  log:      $LOG"
echo "  buffer:   /workspace/iris/ai-memory/closeout-buffer/$CALL/"
echo "  pc snapshots: ON in config (interval 180s). This watcher does not touch the PC."
echo "  when pc_snapshot_due.json appears, run archive_stage.py via ListMachines+Shell"
echo "    on <PC_HOSTNAME> only, CopyToBox the zip, then:"
echo "    python3 $JOB/ingest_pc_partial.py $CALL <path-to-zip>"
echo "  stop:  $JOB/stop_buffer.sh $CALL"
echo "  seal:  $JOB/seal_buffer.sh $CALL   (after stop; does not run official close-out)"
