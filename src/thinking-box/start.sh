#!/usr/bin/env bash
# Start the thinking box in the background. Refuses while config/thinking_box.json has enabled=false.
# Safe to run twice: a second copy will not start (pid file + flock).
exec python3 -B "$(dirname "$(readlink -f "$0")")/thinking_box.py" start
