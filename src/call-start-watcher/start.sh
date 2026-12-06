#!/usr/bin/env bash
# Start the box-side call-start watcher (detached).
# Off the voice turn path. Does not touch the PC, IrisCall, epicenter, or HOT_START.
set -euo pipefail
JOB="/workspace/iris/jobs/call-start-watcher"
cd "$JOB"
exec python3 -u "$JOB/call_start_watcher.py" start "$@"
