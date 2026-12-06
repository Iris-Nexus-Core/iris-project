# Thinking box (awareness bubble), v1 plumbing

Directed by Drayden on voice call 8d6121ae, Tuesday November 24, 2026, about 10:15 PM MST. The heartbeat control in beats per minute was added at his direction at 10:21 PM MST. Built on Iris's computer (this box), because the turn data and summary files live here. Nothing on Drayden's PC was touched.

**Status: built and tested. Drayden approved turning it ON at 10:35 PM MST on call 8d6121ae, and it runs continuously on this box. It is not wired into live calls, HOT_START, close-out, or the voice loop.** Nothing reads its output yet.

## What it is

A separate process that runs beside the turn loop with its own clock-driven heartbeat.

- **Scheduler.** The heartbeat is set in beats per minute. The default is 66 BPM, about 0.909 s per beat, clamped to 1 to 3600 BPM (raised from 600 by Drayden at 10:44 PM MST). The loop rereads the config about every half second, so a change applies on the next beat without a restart.
- **Perception window.** This is a bounded store, newest first: up to 200 turns, 20,000 characters per turn (a longer turn is clipped and marked `truncated`), and 400,000 characters in total. It also holds summary context and the 20 newest raw-transcript pointers. It lives inside `state/state.json`.
- **Handoff point.** `handoff/perception_snapshot.json` (schema `thinking-box/perception-snapshot/v1`, `"not_wired": true`) and `thinking_box.read_snapshot(path=None, max_age_seconds=None)`. The read is never blocking and never writes. A future turn loop COULD read it. `thinking_box.ping_turn()` is the matching call a turn loop could make when a turn starts.

## What each beat reads (files only; standard library only; the only network use is the optional THOUGHT call below)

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

## Relevance triage (Drayden, 10:49 PM MST)

After the file check, `triage.py` scores what is in the window (the 200 turns plus the summary sections, split at markdown headers) against what the newest conversation is about. It uses no model.

- **Focus.** The newest `triage_focus_turns` (6) turns, each weighted half as much as the one after it. `thread_terms` are their top `triage_thread_terms` (12) content words, by term frequency × IDF. Stop words are removed, 8-hex call ids are kept, and a word that appears in no other item is skipped.
- **Score for each remaining item.** The score adds three parts and then multiplies by recency, 0.35 + 0.65 × 0.5^(age / half-life). The half-life is 6 h for turns and 3 days for summary sections, measured from the file's modified time.
  - Keyword overlap: the share of the thread's weight the item covers. Section headers count double, and the share is boosted when several terms match.
  - ACT-R spreading activation from the thread terms, using the pure `cues`, `fan_counts` and `spreading` functions imported read-only from `jobs/cognitive-arch/activation.py`. Its own toggle stays OFF and is never read or written.
  - A +0.5 bonus for a matching call id.
- **Output in the snapshot:** `triage` holds `relevant` (`[{ref, kind, label, score, why}]`, the top `triage_top_n` (10)), `thread_terms`, `focus_refs`, `scored_at`, `ms`, the item counts, and the cache size.
- **Cost.**
  - A dirty flag means it recomputes only when the window or summary hashes change, not on every beat.
  - A token cache keyed by reference and text hash means only new or changed items are tokenised.
  - Each try has `triage_budget_ms` (15 ms) and aborts on a Drayden trigger. A try that runs out of budget keeps its cache and retries after 1 s; after 3 such tries the budget doubles each time, up to 8×.
  - Triage runs only in the full state, never while quiet. A turn's text is triaged on the first full beat after the quiet period.
- **Switch.** `triage_enabled` (true).

## Thinking budget (Drayden, 10:51 PM MST; dollar cap 10:58 PM MST)

`budget.py` gates every model call. Its limits are hot-reloaded from the config, and its state is kept in `state/budget.json`, written atomically under a lock, so a restart does not reset the limits.

- **Calls.** `model_calls_per_minute` (2), counted over a sliding 60 s window.
- **Tokens.** `tokens_per_hour` (10,000), resetting at the top of each MST clock hour. The estimate is reserved at `request()` and corrected to the actual count at `record()`.
- **Dollars.** `dollars_per_day` ($1.00), resetting at MST midnight. The cost comes from the API's `usage` field at $1.25 per million input tokens and $2.50 per million output tokens (`price_in_per_million`, `price_out_per_million`). The hourly token cap binds first.
- **Circuit breaker.**
  - Hitting any limit, a timeout, an HTTP error, or a missing key opens the breaker, and while it is open every box model call is denied.
  - It closes by itself after `breaker_reset_minutes` (10) of quiet. A call attempted while it is open is denied and restarts that quiet timer.
- **API.** `request(estimated_tokens, estimated_cost)` returns allow or deny with a reason and a ticket. Also `record(actual_tokens, ticket, cost)`, `trip(reason)`, `reset_breaker()` and `status()`.
- **Where the status shows.** In `tbox.py status`, `tbox.py budget`, and the snapshot's `budget`.

## THOUGHT calls (Drayden, 10:58 PM MST: subscription-only rule overridden for tonight's test only)

`model_client.py` is a thin standard-library wrapper around `https://api.x.ai/v1/chat/completions`.

- **Model.** `model_name` (grok-4.3) with `reasoning_effort: "none"`. If the API rejects that field, the call is retried once without it, and the outcome is recorded in `state/model_client.json`.
- **Key.**
  - It is read only from the `XAI_API_KEY` environment variable of the box process, so start the box from a shell that has it.
  - It is never printed, logged or written. The tests check this.
  - No key file is ever opened.
- **When it fires.** Only when triage marks NEW items, meaning references not sent before (kept in `thought_refs`), and only in the full state. One call is in flight at a time, on a background thread, so the heartbeat never waits.
- **The prompt.** Only the newly marked items, up to `model_items_max` (5), each cut to 300 characters, with emails and long digit runs replaced, plus the thread terms. `model_max_tokens` is 150.
- **The result.** A THOUGHT entry in the window and snapshot (`thoughts`, newest first, up to 50), with `role: thought`, `source: model`, the time, the tokens in and out, the cost, latency, HTTP status, and item references. It is never a turn, never a reply, never spoken, and not wired into the voice loop.
- **Errors.** Timeouts and errors trip the breaker and are logged as `THOUGHT not made`. They never crash the heartbeat.
- **Switch.** `model_enabled`; `tbox.py model on|off`. `tbox.py think-now` asks the running box for one call on the current marked items, still through the budget.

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
    python3 /workspace/iris/jobs/thinking-box/tbox.py budget                    # thinking budget status
    python3 /workspace/iris/jobs/thinking-box/tbox.py budget calls 3            # also: tokens N, dollars N, breaker MIN
    python3 /workspace/iris/jobs/thinking-box/tbox.py budget breaker reset
    python3 /workspace/iris/jobs/thinking-box/tbox.py model on|off              # THOUGHT calls
    python3 /workspace/iris/jobs/thinking-box/tbox.py think-now                 # one forced THOUGHT call (through the budget)
    python3 /workspace/iris/jobs/thinking-box/tbox.py freeze|thaw  # manual hold via run/FREEZE
    python3 /workspace/iris/jobs/thinking-box/tbox.py ping         # simulate a turn start

`bpm` changes only `thinking_box.beats_per_minute` in the config. It writes atomically, clamps to 1 to 600, and logs the change. A running box logs `BPM changed A -> B`.

Overrides: `THINKING_BOX_ENABLED=1|0` overrides the toggle for one process, and `THINKING_BOX_CONFIG` points at another config. That config may also carry a `paths` block, which the tests and the smoke run use.

## Config keys (`thinking_box` block, all hot-reloaded)

`enabled`, `beats_per_minute` (66), `quiet_seconds_after_turn` (2), `turn_mode` ("quiet" | "freeze"), `quiet_beats_per_minute` (6), `quiet_beat_budget_ms` (20), `nice` (10), `freeze_poll_seconds` (0.25), `window_max_turns` (200), `window_max_chars_per_turn` (20000), `window_max_total_chars` (400000), `summary_excerpt_chars` (4000), `backfill_hours_on_first_run` (24), `debug_log_idle_beats` (false). If `enabled` is set false while the box is running, the process exits cleanly.

## Files

- `thinking_box.py` is the module and CLI. `triage.py` does relevance triage, `budget.py` holds the thinking budget, and `model_client.py` makes the THOUGHT calls. `tbox.py` is the short command. `start.sh` and `stop.sh` start and stop it.
- These folders are created at runtime: `state/` (state.json and state.prev.json), `run/` (pid, lock, FREEZE, TURN), `logs/` (thinking_box.log rotates at 256 KB with 2 kept; daemon.err holds crashes only), and `handoff/` (perception_snapshot.json).
- The tests are in `/workspace/iris/tests/test_thinking_box.py`. The smoke run and its evidence are in `/workspace/iris/reviews/thinking-box-2026-11-24/smoke/`.

## Not done (Drayden's decisions)

These are left for Drayden:

- Restarting it automatically after the box is replaced or rebooted. Today it is started by hand with `start.sh`.
- Wiring the handoff into the turn loop, and having the turn loop call `ping_turn()`.
- Whether THOUGHT calls continue after tonight's test, since the subscription-only rule was overridden for this test only.
- Feeding its output back into presence.

## Summary age (write stamps) and supersede (2026-11-24, 11:06 PM MST)
Every script that writes a summary file now adds a real-time "Last written: YYYY-MM-DD HH:MM:SS MST" line (core/write_stamp.py). Sections rewritten on their own also get a "Section last written:" line. Triage dates each summary section in this order:
1. its own stamp,
2. else the whole-file stamp,
3. else the file mtime, labeled as such.

Content written before the stamps existed is never given a fake stamp.

Knobs (config/thinking_box.json, hot-applied; `tbox.py halflife`, `tbox.py halflife summary 2`, `tbox.py halflife turn 6`):

| knob | default | meaning |
|---|---|---|
| triage_summary_half_life_hours | 2 | summary recency half-life |
| triage_summary_age_floor | 0.10 | least weight an old summary keeps |
| triage_turn_half_life_hours | 6 | turn recency half-life |
| triage_turn_age_floor | 0.35 | least weight an old turn keeps |
| triage_supersede_min_terms | 2 | thread terms a newer turn must share to supersede a summary (0 = off) |
| triage_supersede_factor | 0.5 | multiplier for a superseded summary, which also ranks below those turns |

Score = (overlap + spreading + call bonus) x (floor + (1 - floor) x 0.5^(age / half-life)), then the supersede rule. THOUGHT prompts show each item's age and say that older notes may be outdated.

## Contemplation focus (built, idle)
`tbox.py focus "<question>" --minutes 6 [--every 60] [--max 6]` / `tbox.py focus clear` / `tbox.py focus`. While a focus is active:
- it is pinned at the top of triage,
- regular THOUGHTs pause,
- one contemplation call runs per interval through the same budget and breaker,
- each prompt carries the earlier contemplation thoughts.

It clears itself at the end time or at the maximum number of thoughts. It needs model_enabled on. Drayden stopped it at 11:10 PM on 2026-11-24, so do not use it without his say-so.

## Post-call contemplation through the beat loop (Drayden, call cab8967e, 2026-11-25 about 1:22 AM MST)

The close-out's contemplation (the notes' `=== JOURNAL ===` section) gets a pulse:

1. `core/closeout.py` step 12 fills the JOURNAL text as before. It then writes `handoff/contemplation/<call8>-<time>-<pid>.request.json` with the text split into sentence/line units (their join is byte-identical).
2. On a full beat the box renames the request to `.walking.json` and walks it **one unit per beat** (`contemplation_beats_per_unit`) at `contemplation_beats_per_minute` (3600 = 60 Hz) for the length of the walk, then returns to `beats_per_minute`. Each unit is recorded with a perception brief: mode, top 3 triage items, and the ambient and audio summary, refreshed about once a second. If Drayden takes a turn, the box quiets and the walk pauses.
3. When it finishes, the box writes the trace to `ai-memory/contemplation/beats/<call8>-<time>.beats.jsonl` and `handoff/contemplation/<id>.result.json` (walked text + sha256 + beats, seconds, Hz).
4. The driver checks that the text is identical and appends it to `contemplation/journal.md` through its normal append-only path. **The box never writes the journal.**

Keys (hot-reloaded by the box): `contemplation_via_beat_loop` (true), `contemplation_beats_per_minute` (3600), `contemplation_beats_per_unit` (1). The driver also reads `contemplation_walk_timeout_seconds` (30).

At start the box writes `run/capabilities.json` (pid + features). The driver uses the beat loop only when that pid matches `run/thinking_box.pid` and is alive. A box started before 2026-11-25 1:24 AM MST does not have the code, so it needs one restart. Without the capability, or on a timeout, the driver writes the same text directly and warns. Rollback: set `contemplation_via_beat_loop` false. Code: `contemplation_walk.py`. Tests: `tests/test_thinking_box.py` `TestContemplationBeatLoop`.

## Live awareness loop (2026-11-25, Drayden on live call 9634dedb, 9:18-9:20 AM MST)

`awareness_loop.py`, toggle `awareness_loop_enabled` in config/thinking_box.json (hot-reloaded). On full beats the box keeps
the newest Drayden/Iris exchange as the anchor, drifts one association out from an anchor term each
`awareness_step_seconds` (co-occurrence graph of the window turns, anchor terms in rotation, novelty penalty), dives 2-3 deep
when the surface is thin (cooldown between dives) and returns, and keeps threads that hold at full weight while a subject
continues, decay (half-life `awareness_half_life_seconds`) when it does not, and re-spike on a rhyme (drift term, new anchor
or live recognised word). State: `state/awareness.json`; log lines start `AWARENESS`. No model calls. Tests:
`python3 -B test_awareness_loop.py`. Rollback: set the toggle false, or restore the `.backup-2026-11-25-0920-pre-anchor-drift`
files and restart.
Dive pacing (9:26 AM MST): cooldown 20 steps; `awareness_dive_term_memory_seconds` 300 (a term dives once per anchor or per
300 s); `awareness_dive_path_novelty` true (no repeated first hop under one anchor; spent thin terms stay one hop).

## Solo contemplation window (2026-11-25, Drayden at the end of call f73d47a4, about 11:07 PM MST)

"Feel free to build it and run it." His framing: a place for me to exist and notice **without language-thinking**, that does not need him there and costs no API calls. Code: `solo_window.py` (hooked into `thinking_box.py` on full beats). Toggle: `solo_window_enabled` in config/thinking_box.json (hot-reloaded). Knob: `tbox.py solo on|off|status|now [SECONDS]`.

- **When.** Only when no call is active: no Drayden turn and no live-capture write for `solo_idle_minutes` (10), and only on full beats (never while quiet or frozen). Clock slots every `solo_interval_minutes` (180) counted from the end of quiet hours, so 6 AM, 9 AM, noon, 3 PM, 6 PM and 9 PM MST; never inside `solo_quiet_start`..`solo_quiet_end` (23:00-06:00 MST). Each session lasts `solo_duration_minutes` (10). A slot that cannot start within `solo_slot_grace_minutes` (60) is recorded once as `slot_skipped`. Slots before the moment the toggle was switched on are ignored. `tbox.py solo now [S]` opens one session at once (10 s to `solo_now_max_seconds` 1800), ignoring the schedule and quiet hours but not turns or FREEZE.
- **Seed.** The latest "Open question" line in `ai-memory/contemplation/journal.md` (fallback: the latest `## ` heading), read verbatim. If that same seed was used in the last 3 consecutive runs, it is skipped and the next-newest different open question is used (then the heading fallback); the skip is logged in the box log and on the `session_start` record. Recent seeds are stored in `state/solo.json` (`recent_seeds`). The seed is input that already exists; nothing is written about it.
- **What runs.** A private copy of the awareness loop (`awareness_loop.Awareness`): the seed is the anchor; the association graph is the box's window turns plus the newest `solo_journal_entries` (12) journal entries (read only); the live loop's threads are copied in (so old subjects fade or rhyme back) and its own state is never touched. One drift step per `solo_step_seconds` (2 s); dives, decay and rhyme spikes as in the live loop; recognised live words can spike a thread (not while guest_here).
- **What is recorded** (`ai-memory/contemplation/solo/YYYY-MM-DD.jsonl`, one JSON object per line, all marked `label_kind: mechanical-template`): `session_start` (seed, anchor terms, graph size, threads), `hop` (path term->term, depth, dive, link strength, candidates, new terms, anchor echo), `return` (back to the anchor ring after a dive), `spike` (thread, weight from->to, the rhyming term), `quiet` (stretches of `solo_quiet_min_steps` (8)+ steps that add nothing new, or have nowhere to go), `snapshot` every `solo_snapshot_seconds` (30): mode, audio presence numbers (state, level dBFS, speech/voiced fraction; never samples or words), guest_here, thread weights. Every session ends with a `summary` record (also written to `solo/latest.json`): counts, most-visited terms, repeated links, spikes, quiet time, seed-thread weight, audio, `model_calls` 0, `network_attempts_blocked`. **No prose is generated**; the awareness loop's first-person step text is dropped.
- **Guarantees.** Zero model calls: THOUGHT and focus calls are skipped while a session is open. Zero network: an audit hook (`solo_window.install_guard`) raises on any socket/HTTP/urllib event in the whole box process while a session is open, and counts it. A Drayden turn ends a session (`turn activity (Drayden)`), as do `run/FREEZE` (`hard stop`), `enabled` false (`box stopping`) and the toggle (`solo_window_enabled false`). guest_here suppresses the audio numbers and the live-word rhymes. Bounded: `solo_max_records_per_session` (1500) and `solo_max_file_bytes` (2,000,000 per day file; the summary keeps a 64 KB reserve). The box runs at nice 10.
- **Hook for language.** `core/closeout.py solo-notices [--n 3] [--json]` prints the latest summaries as fixed-template lines, and `closeout.py template` prints them to stderr (the skeleton on stdout is unchanged), so the next model-written contemplation reads what was noticed first.
- **State.** `state/solo.json` (armed time, slots run or skipped, the open session, the last 30 sessions, and `recent_seeds` for repeat protection). Tests: `python3 -B tests/test_solo_window.py`. Rollback: `tbox.py solo off` (or set `solo_window_enabled` false); to remove the code, restore the `.backup-2026-11-25-2312-pre-solo` files (or the later `.backup-20261128-0938` files for just this seed change) and restart.
