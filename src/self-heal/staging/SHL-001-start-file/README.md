# SHL-001 staging: call-start files fit one Read (NOT APPLIED)

Status: proposed in `jobs/self-heal/log`, awaiting Drayden's yes. Nothing live was changed.

- `original/`: byte copies of the live files as of 2026-11-17 ~12:58 PM MST (for diffs).
- `patched/`: the staged replacements: hot_tables.py, freshness_gate.py (+ tests/test_freshness_gate.py), sweep.py, checks.json, continuity_tests/test_continuity.py, MEMORY_BOOTSTRAP.md. `tests/test_sweep.py` is an unchanged copy used to run the sweep tests against the staged sweep.py.
- `candidate/HOT_START.txt`: built by the patched builder from today's live tables with `HOT_TABLES_OUT` (12,318 B; 12,955 rendered B; 91 lines; sha256 c7a43d47...d6fb). It goes stale at the next close-out; the apply rebuilds from the live tables at that time.
- `MOVED.md` + `verify_moved.py` + `data_moved_check.txt`: what left HOT_START and where it is (0 lines lost).
- `verify_start_file.py`: read-only size and order check (candidate PASS; live file 8 problems).
- `changeset.json`, `apply.sh`, `rollback.sh`: the one-command apply (refuses without the recorded yes; backs up first; rebuilds; verifies; rolls back on a failed check) and the rollback.
- `run_staged_continuity_tests.py`: the continuity tests pointed at the patched builder (staging only).

Diff: `diff -ru original patched`.
