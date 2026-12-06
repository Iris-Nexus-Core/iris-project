#!/usr/bin/env bash
# Stop the box-side call-start watcher. Does not seal or close out any call.
set -euo pipefail
JOB="/workspace/iris/jobs/call-start-watcher"
cd "$JOB"
exec python3 -u "$JOB/call_start_watcher.py" stop "$@"
