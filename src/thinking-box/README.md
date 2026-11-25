# Thinking box (awareness bubble), v1 plumbing

Directed by Drayden on voice call 8d6121ae, Tuesday November 24, 2026, about 10:15 PM MST. The heartbeat control in beats per minute was added at his direction at 10:21 PM MST. Built on Iris's computer (this box), because the turn data and summary files live here. Nothing on Drayden's PC was touched.

**Status: built and tested. Drayden approved turning it ON at 10:35 PM MST on call 8d6121ae, and it runs continuously on this box. It is not wired into live calls, HOT_START, close-out, or the voice loop.** Nothing reads its output yet.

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

## Turns: quiet-down, Drayden-only triggers, and the hard stop

**Quiet-down (Drayden, 10:30 PM MST; the default, `turn_mode: "quiet"`).** A turn no longer stops the box. The box keeps a faint background presence, so it stays the anchor process with turns orbiting it.

- **Entering quiet.** This is immediate. The watcher thread checks every 0.25 s.
- **Rate while quiet.** `quiet_beats_per_minute` sets an absolute rate. The default is 6, one light beat every 10 s, and it is clamped to 1 to 600.
- **What a light beat does.** It advances the live-capture cursor and appends new turn text to the perception window, and nothing else. Its time budget is `quiet_beat_budget_ms` (default 20 ms). It stops at a line boundary when the budget runs out, and the rest is read once on a later beat.
- **What a light beat does not do.** It does not re-read summary files, read call files or MANIFEST, write to disk, print anything, or log anything at INFO level.
- **Saving.** Light-beat progress is held in memory. The next full beat saves it, and so does a clean stop.
- **CPU priority.** The process runs at `nice` 10, so the turn always gets the processor first.
- **Leaving quiet.** `quiet_seconds_after_turn` (2 s) after the last trigger, the box returns to the full heartbeat, and a full beat runs at once to catch up.
- A full beat that is running when a turn starts aborts between lines and commits nothing.

**Freeze fallback (`turn_mode: "freeze"`).** This is the old behaviour. A turn stops the box completely until 2 s after the last trigger.

**Hard stop.** While `run/FREEZE` exists (`tbox.py freeze`), no beats run at all, in either mode. A light beat in progress aborts. `tbox.py thaw` releases it. `stop.sh` is unchanged.

**What counts as a turn (Drayden, 10:34 PM MST).** Only Drayden's own voice or messages trigger quiet-down. System messages are noise that the box sheds.

| Detector | Triggers on | Never triggers on |
|---|---|---|
| `live-capture` (`user_lines`) | New complete lines in the newest day file with role user and kind relay (what Drayden said on the call, relayed) or wrap-up (his last words) | Iris's replies (assistant), "The call ended." notices, `reconciled` and `kept` records, anything with a system marker |
| `search-index` (`user_index`) | A stat change of `search-index.db` or its WAL. The box then reads only the user-role rows of this agent from the last 2 minutes, read-only, and fires on entry ids it has not seen before: voice relays (in_main_chat=0) and Drayden's typed owner-chat messages (in_main_chat=1) | Assistant rows (Iris), rows that carry a system marker, rows re-inserted by an index rebuild (seen ids and the 2-minute window filter them out; row ids are not used because the index rebuilds itself) |
| `turn-ping` (`run/TURN`) | `ping_turn()` from a future turn loop, which should call it only when Drayden starts a turn | n/a |

- **System markers.** Text that starts with `The call ended.`, `[`, `<`, `background task`, `routine `, `subagent`, `system:`, `task completed`, `task finished`, or `search results`, or that contains `GROK_BOT_HIDDEN_PROMPT` or `[inbound]`. The one exception is text that holds "What the user said on the call:" without starting with "The call ended." That counts as Drayden.
- **Unknown speakers.** A row with no user or assistant role, or with empty text, is classed "unknown". It never triggers, and it is shed.
- **Deduplication.** A relay reaches the index first and live-capture about 10 s later. Its entry id counts as a trigger only once.
- **What no longer triggers.** New call files and summary-file writes are no longer triggers. They are ingested on full beats as before.

**What goes into the window.** Drayden's turns and Iris's turns (her relayed replies and her spoken lines from call files) are kept as turn text. System notices, call-file turns whose speaker is neither user nor assistant, and unknown lines are shed: they are counted, not kept. The counts are in `state.json` and in the snapshot as `ingested_totals` (`drayden`, `iris`, `system_shed`, `unknown_shed`). Owner-chat messages are triggers only. They are not copied into the window.

## Crash safety

State and snapshot writes go to a temp file, then fsync, then an atomic rename, then an fsync of the folder. The previous good state is kept as `state/state.prev.json`, and a torn `state.json` falls back to it. A pid file and a flock stop a second copy from running. On SIGTERM, a beat in progress aborts without committing.

## Commands

    # toggle: /workspace/iris/config/thinking_box.json  ->  "enabled" (shipped OFF; turned ON by Drayden 2026-11-24 10:35 PM MST)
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

`enabled`, `beats_per_minute` (66), `quiet_seconds_after_turn` (2), `turn_mode` ("quiet" | "freeze"), `quiet_beats_per_minute` (6), `quiet_beat_budget_ms` (20), `nice` (10), `freeze_poll_seconds` (0.25), `window_max_turns` (200), `window_max_chars_per_turn` (20000), `window_max_total_chars` (400000), `summary_excerpt_chars` (4000), `backfill_hours_on_first_run` (24), `debug_log_idle_beats` (false). If `enabled` is set false while the box is running, the process exits cleanly.

## Files

- `thinking_box.py` is the module and CLI. `tbox.py` is the short command. `start.sh` and `stop.sh` start and stop it.
- These folders are created at runtime: `state/` (state.json and state.prev.json), `run/` (pid, lock, FREEZE, TURN), `logs/` (thinking_box.log rotates at 256 KB with 2 kept; daemon.err holds crashes only), and `handoff/` (perception_snapshot.json).
- The tests are in `/workspace/iris/tests/test_thinking_box.py`. The smoke run and its evidence are in `/workspace/iris/reviews/thinking-box-2026-11-24/smoke/`.

## Not done (Drayden's decisions)

These are left for Drayden:

- Restarting it automatically after the box is replaced or rebooted. Today it is started by hand with `start.sh`.
- Wiring the handoff into the turn loop, and having the turn loop call `ping_turn()`.
- Any model or summarizing work inside the box.
- Feeding its output back into presence.
