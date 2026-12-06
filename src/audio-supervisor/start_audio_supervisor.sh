#!/bin/bash
# Start the audio supervisor in the background. Safe to re-run (single-instance flock inside the program).
# Does NOT remove the stop file: if state/SUPERVISOR_STOP exists it refuses. Built 2026-11-27, call 488d4e67.
JOB=/workspace/iris/jobs/audio-supervisor
mkdir -p "$JOB/state" "$JOB/logs"
if [ -f "$JOB/state/SUPERVISOR_STOP" ]; then echo "audio_supervisor held by state/SUPERVISOR_STOP"; exit 0; fi
cd "$JOB"
nohup python3 -B audio_supervisor.py run --stop-file "$JOB/state/SUPERVISOR_STOP" >> "$JOB/logs/supervisor_stdout.log" 2>&1 &
sleep 0.5
echo "audio_supervisor start requested (pid $!); log $JOB/logs/supervisor.log"
