#!/usr/bin/env bash
# Run every test_*.py under tests/ and src/ with unittest, one process per file.
# Usage: scripts/run_tests.sh [path-filter]
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
filter="${1:-}"
pass=0; fail=0
while IFS= read -r f; do
  [[ -n "$filter" && "$f" != *"$filter"* ]] && continue
  if (cd "$(dirname "$f")" && python3 -m unittest -q "$(basename "${f%.py}")" >/dev/null 2>&1); then
    pass=$((pass+1)); echo "PASS $f"
  else
    fail=$((fail+1)); echo "FAIL $f"
  fi
done < <(find "$root/tests" "$root/src" -name 'test_*.py' -not -path '*/staging/*' | sort)
echo "passed=$pass failed=$fail"
[[ $fail -eq 0 ]]
