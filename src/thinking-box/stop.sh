#!/usr/bin/env bash
# Stop the thinking box (SIGTERM; a beat in progress aborts and commits nothing).
exec python3 -B "$(dirname "$(readlink -f "$0")")/thinking_box.py" stop
