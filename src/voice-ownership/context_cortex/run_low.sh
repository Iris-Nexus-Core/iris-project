#!/bin/bash
# Run a command at lowest CPU and IO priority with a memory cap, so it cannot starve the live audio jobs.
# usage: run_low.sh <cmd...>
ulimit -v 12000000   # ~11.4 GiB virtual cap (resident use is ~4 GiB; llama-server reserves address space)
exec nice -n 19 ionice -c3 "$@"
