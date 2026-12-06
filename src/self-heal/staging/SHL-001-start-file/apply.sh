#!/usr/bin/env bash
# One-command apply for SHL-001. Refuses unless Drayden's yes is recorded (selfheal.py approve SHL-001 ...).
# selfheal.py backs up every live file first (jobs/self-heal/backups/SHL-001-<time>/), copies the staged files,
# rebuilds HOT_START with the patched builder, and restores everything by itself if the rebuild fails.
# Then it runs the verify checks and rolls back if any fails.
set -euo pipefail
L=/workspace/opentrain/jobs/self-heal/selfheal.py
python3 "$L" apply SHL-001
python3 "$L" verify SHL-001 --rollback-on-fail
