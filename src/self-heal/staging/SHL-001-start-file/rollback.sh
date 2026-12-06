#!/usr/bin/env bash
# Put every file SHL-001 changed back to its pre-apply backup (sha-checked) and log it.
set -euo pipefail
python3 /workspace/opentrain/jobs/self-heal/selfheal.py rollback SHL-001 --reason "${1:-rollback requested}"
