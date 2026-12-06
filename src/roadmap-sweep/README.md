# Roadmap sweep (read-only overseer)

Built Tuesday, November 17, 2026, about 11:45 AM MST, by Iris at Drayden's direction (voice call abffcdf5).

## 1. Purpose

The roadmap sweep gives an overseer view of the whole project. It checks documentation, tests and coverage across the project and flags anything that is drifting before it becomes a gap. It is meant to run about once a week, not on every commit. It is read-only: it never changes a project file, and it writes only its own reports in `reports/`.

## 2. Terms

- **Check:** one question the sweep answers, with an ID (for example `B3`), a status, a plain reason and the files it looked at.
- **Status:** PASS means the check is satisfied. WARN means something is drifting or could not be confirmed, but nothing is broken. FAIL means a gap that needs attention now.
- **Suite:** a project's existing unit tests, run with `python3 -B -m unittest discover`.
- **Floor:** the smallest test count a suite is allowed to report (`min_tests` in `checks.json`). A drop below the floor suggests a test was removed or stopped being discovered.
- **Patent-relevant candidate:** a piece of work Drayden named as worth tracking for possible patent value. The sweep only tracks where each one lives. It makes no claims, states no prior art and gives no legal opinion.
- **Drift:** a slow change that is not yet a failure, such as HOT_START growing toward its cap or a standing item that has not been touched in weeks.

## 3. How to run it

    python3 -B /workspace/iris/jobs/roadmap-sweep/sweep.py

It exits 0 when every check is PASS or WARN, and 1 when any check is FAIL. A full run takes about 10 seconds today; the target is under 2 minutes.

Options: `--config <file>` (default `checks.json`), `--root <dir>` (overrides `project_root`), `--out <dir>` (default `reports/`), `--date YYYY-MM-DD`, and `--no-suites` (skips the test suites; each one then shows WARN).

The sweep's own tests:

    cd /workspace/iris/jobs/roadmap-sweep && python3 -B -m unittest discover -s tests -v

## 4. What it checks, and the reason behind each check

### Group 1: base-agent-beta (`jobs/base-agent-beta`)

- **B1. The README documents every phase.** Each of phases 1 to 9 must be named in a README heading or table row. Reason: a phase that is built but not described cannot be reviewed, explained to a tester or carried into Iris.
- **B2. FUTURE.md exists.** Reason: the open questions and conservative defaults for each phase live there; losing it loses the record of what was deliberately left undecided.
- **B3. BUILD_PHASE and `__version__` agree.** The version must start with `0.<BUILD_PHASE>.`, any `phaseN` suffix must match, BUILD_PHASE must equal the roadmap's expected phase (9), and the README must state the same version (WARN if it does not). The values are read as text, not imported, so no bytecode is written. Reason: a version that disagrees with itself is how status reports start to contradict each other.
- **B4. A test file exists for every phase** (`tests/test_phase1.py` to `tests/test_phase9.py`). Reason: a phase without its own tests can lose behaviour silently.

### Group 2: patent-relevant candidates

- **P0. The tracker exists.** `patent_candidates.json` lists each candidate and its paths.
- **PC-1 to PC-5. Each candidate is still tracked.** The candidates are the turn-taking model (conduct layer plus conduct-eval) and the continuity stack: the close-of-call flag, the topics index, the replay rule (`restate_on_cutoff`) and memory weighting (distance times importance). For each, the sweep confirms an implementation file and tests (missing is FAIL), and a description and a dated record (missing is WARN). An entry may carry a regex that must match inside the file, so a file that exists but no longer contains the work is caught. Reason: the record of when and where each idea was built has to stay intact and dated; it is the evidence trail.

### Group 3: post-build audit


### Group 4: drift

- **D1. HOT_START size.** WARN at 95% of the 16,384-byte cap, FAIL over the cap. Reason: over the cap, the tail can be cut at load.
- **D2. Digest freshness.** Runs `jobs/freshness-gate/freshness_gate.py` in its normal read-only mode. Exit 0 is PASS (WARN if it reports warnings other than X1); exit 1 (stale) is WARN; exit 2 (missing) is FAIL. The X1 warning is ignored by default because the box-to-PC comparison needs a value read on the PC. Reason: the Nov 15 stale-digest incident went unnoticed.
- **D3. Standing items are not stale.** Best effort, WARN only. The header date of `ai-memory/hot/where_we_are.md` must be within 14 days, and any bullet whose newest written date is older than 14 days is listed by line number. The report cites line numbers only and never copies item text. Reason: an open item that nobody touches for two weeks is drifting.

## 5. Output

- `reports/sweep_<YYYY-MM-DD>.md`: the readable report. It has the overall status, changes since the previous run (new FAILs, new WARNs, resolved items, checks added or removed), a summary table and each check's reason and files. A second run on the same day overwrites that day's report.
- `reports/sweep_<YYYY-MM-DD>.json`: the same content as data.
- `reports/sweep_log.jsonl`: one line per run, with the date, run time, overall status, counts, exit code, runtime, report name, the sha256 of the Markdown report and each check's status. The next run compares itself to the last line.

## 6. Adding a check without code changes

- **A new suite:** add an entry to `suites` in `checks.json` (`id`, `name`, `path`, `top_level` set to `"."` when `tests/` has an `__init__.py`, otherwise `null`, `min_tests`, `max_skipped`).
- **A new phase:** add its number to `phases` and update `expected_build_phase`.
- **A new candidate:** add an entry to `patent_candidates.json` with `implementation`, `tests`, `docs` and `dated_records`.
- **Thresholds:** `hot_start_warn_pct`, `stale_days`, `freshness_gate_status_by_exit` and `freshness_gate_ignore_warnings` are all in `checks.json`.

## 7. Read-only guarantee

The sweep opens project files for reading only. Its only writes are the three report files above. It does not delete, move or rename anything, and it uses no network. Suites and the gate run with bytecode writing turned off. A test confirms that a fixture project is byte-for-byte and mtime-identical after a run with no `__pycache__` created, and another scans the source for write, delete and network calls. On the first real run, a listing of every file under `/workspace/iris` (outside this folder) was identical before and after.

## 8. Schedule

Weekly is the intended rate. No schedule is set up yet. Setting one up (a weekly routine) waits for approval.
