# Thinking box (awareness bubble), v1 plumbing

Directed by Drayden on voice call 8d6121ae, Tuesday November 24, 2026, about 10:15 PM MST. The heartbeat control in beats per minute was added at his direction at 10:21 PM MST. Built on Iris's computer (this box), because the turn data and summary files live here. Nothing on Drayden's PC was touched.

**Status: built, tested, shipped OFF. Not wired into live calls, HOT_START, close-out, or the voice loop.** Nothing reads its output yet.

## What it is

A separate process that runs beside the turn loop with its own clock-driven heartbeat.

- **Scheduler.** The heartbeat is set in beats per minute. The default is 66 BPM, about 0.909 s per beat, clamped to 1 to 600 BPM. The loop rereads the config about every half second, so a change applies on the next beat without a restart.
- **Perception window.** This is a bounded store, newest first: up to 200 turns, 20,000 characters per turn (a longer turn is clipped and marked `truncated`), and 400,000 characters in total. It also holds summary context and the 20 newest raw-transcript pointers. It lives inside `state/state.json`.
- **Handoff point.** `handoff/perception_snapshot.json` (schema `thinking-box/perception-snapshot/v1`, `"not_wired": true`) and `thinking_box.read_snapshot(path=None, max_age_seconds=None)`. The read is never blocking and never writes. A future turn loop COULD read it. `thinking_box.ping_turn()` is the matching call a turn loop could make when a turn starts.

## What each beat reads (files only; no model, no API, no network, standard library only)

| Source | Path | How it is tracked |
|---|---|---|
| Live turns, both sides (relayed requests and Iris's replies) | `/workspace/voice-monitor/live-capture/day-*.jsonl` | A byte offset per file. Only complete lines are read. Entry ids are deduplicated, and a truncated file is re-read safely. `reconciled` records attach call ids. |
| Finished calls, full spoken turns, both sides | `/home/box/agent-data/agents/4a5feda3-…/voice-calls/call-*.json` | The (mtime, size) of each file, plus the folder's mtime. A half-written file is retried on the next beat. |
| Raw transcript pointers | `ai-memory/transcripts/MANIFEST.jsonl` | A byte offset. Pointers only; the raw files are never opened or edited. |
| Summary context between turns | `SUMMARIES.md`, `CLOSEOUT_NOTES.md`, `hot/HOT_START.txt`, `memory_focus.md`, `where_we_are.md`, `present_shape.md`, `near_field_digest.txt`, `epicenter.md`, `standing_goals.md` | Re-read only when the size or mtime changes. Each entry keeps the sha256, the mtime, and an excerpt: the full file up to 20 KB, the newest block of SUMMARIES.md, or the head of anything else. |

On the first run it backfills 24 hours. Older live files and call files are marked as seen and not ingested, and MANIFEST starts at its end.

**Idle beats are cheap and silent.** Before reading anything, a beat stats the files and compares sizes and mtimes with its cursors. If nothing changed, it reads nothing, writes nothing, prints nothing, and logs nothing. The debug flag `debug_log_idle_beats` is off.

## Preemption: the conversation always wins

A watcher thread polls cheap stat signals every 0.25 s:

- the newest live-capture file,
- the voice-calls folder,
- `search-index.db` and its WAL (inbound relays and messages land there within seconds),
- `run/TURN` (a turn ping).

Any change freezes the loop at once. The loop also freezes, and stays frozen, while the manual sentinel `run/FREEZE` exists.

- A beat that is due while frozen is deferred.
- A beat already running checks the freeze between every line, every turn, and every 64 KB chunk. If the freeze is set, the beat raises `Preempted` and commits nothing. The cursors stay where they were, so the next beat re-reads that work exactly once.

The search-index signal is a heuristic: any message written to the index, not only Drayden's, counts as activity. It errs toward freezing.

## Crash safety

State and snapshot writes go to a temp file, then fsync, then an atomic rename, then an fsync of the folder. The previous good state is kept as `state/state.prev.json`, and a torn `state.json` falls back to it. A pid file and a flock stop a second copy from running. On SIGTERM, a beat in progress aborts without committing.

## Commands

    # toggle: /workspace/iris/config/thinking_box.json  ->  "enabled": false (shipped OFF)
    /workspace/iris/jobs/thinking-box/start.sh          # refuses while OFF (exit 3)
    /workspace/iris/jobs/thinking-box/stop.sh
    python3 /workspace/iris/jobs/thinking-box/tbox.py status
    python3 /workspace/iris/jobs/thinking-box/tbox.py bpm          # show: "66 BPM (0.909 s per beat)"
    python3 /workspace/iris/jobs/thinking-box/tbox.py bpm 66       # set
    python3 /workspace/iris/jobs/thinking-box/tbox.py bpm +10      # up
    python3 /workspace/iris/jobs/thinking-box/tbox.py bpm -10      # down
    python3 /workspace/iris/jobs/thinking-box/tbox.py freeze|thaw  # manual hold via run/FREEZE
    python3 /workspace/iris/jobs/thinking-box/tbox.py ping         # simulate a turn start

`bpm` changes only `thinking_box.beats_per_minute` in the config. It writes atomically, clamps to 1 to 600, and logs the change. A running box logs `BPM changed A -> B`.

Overrides: `THINKING_BOX_ENABLED=1|0` overrides the toggle for one process, and `THINKING_BOX_CONFIG` points at another config. That config may also carry a `paths` block, which the tests and the smoke run use.

## Config keys (`thinking_box` block, all hot-reloaded)

`enabled` (false), `beats_per_minute` (66), `quiet_seconds_after_turn` (20), `freeze_poll_seconds` (0.25), `window_max_turns` (200), `window_max_chars_per_turn` (20000), `window_max_total_chars` (400000), `summary_excerpt_chars` (4000), `backfill_hours_on_first_run` (24), `debug_log_idle_beats` (false). If `enabled` is set false while the box is running, the process exits cleanly.

## Files

- `thinking_box.py` is the module and CLI. `tbox.py` is the short command. `start.sh` and `stop.sh` start and stop it.
- These folders are created at runtime: `state/` (state.json and state.prev.json), `run/` (pid, lock, FREEZE, TURN), `logs/` (thinking_box.log rotates at 256 KB with 2 kept; daemon.err holds crashes only), and `handoff/` (perception_snapshot.json).
- The tests are in `/workspace/iris/tests/test_thinking_box.py`. The smoke run and its evidence are in `/workspace/iris/reviews/thinking-box-2026-11-24/smoke/`.

## Not done (Drayden's decisions)

These are left for Drayden:

- Running it continuously: turning the toggle on, and starting it at boot or from a routine.
- Wiring the handoff into the turn loop, and having the turn loop call `ping_turn()`.
- Any model or summarizing work inside the box.
- Feeding its output back into presence.
- Whether the quiet period should be shorter during calls.
