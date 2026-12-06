#!/usr/bin/env bash
# Verify and seal a call's buffer. Stop the watcher first.
# Does not run the official close-out order (SUMMARIES, HOT_START, digest, epicenter close).
# Usage: seal_buffer.sh <call8>
set -euo pipefail

JOB="/workspace/iris/jobs/closeout-buffer"
cd "$JOB"

if [[ "${1:-}" == "" || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  echo "Usage: $0 <call8>" >&2
  exit 2
fi

CALL="$(python3 - <<PY
import sys
sys.path.insert(0, "$JOB")
import icb_lib as icb
print(icb.normalize_call_id("$1"))
PY
)"

# if a watcher is still running for this call, stop it first (leave buffer)
if [[ -f "$JOB/run/${CALL}.pid" ]]; then
  echo "watcher still running for $CALL; stopping it first"
  "$JOB/stop_buffer.sh" "$CALL"
fi

python3 "$JOB/seal_buffer.py" "$CALL" --config "$JOB/config.json"
