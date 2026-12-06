# Close-out driver (E-1) and overflow search (E-2)

Built 2026-11-24, 5:30 to 5:45 PM MST, for roadmap Decision 7 / Phase 3. Drayden approved the build in chat at 5:05 PM MST (t2623u). The decision is recorded as D-07 in `reviews/Code_Review_Decisions_2026-11-24.md`.

- Code: `core/closeout.py` (driver) and `core/hot_tables.py overflow find` (E-2).
- Toggle: `config/closeout_driver.json`. It ships **OFF**. The env override is `CLOSEOUT_DRIVER_ENABLED=1|0`.
- Tests: `tests/test_closeout_driver.py`, 19 tests covering both toggle positions, the event log, the dependency check, the live-call guard, the epicenter GAP, compare, and overflow find.
- Evidence: `reviews/closeout-driver-2026-11-24/`. This holds the dry run against call 5e743237, the comparison, and the suite runs.

## What it does

You write one notes file. Then `closeout.py run <call8> --notes notes.md` runs in two stages (two-stage close-out, Drayden, live call 77659293, 2026-11-28 9:11 PM MST, t3153u).

**Stage 1, the critical path at hang-up** (model-free; median 0.75 s on a copy of the live tree, was 1.90 s):

1. preflight (validates every notes section, including WINS and the JOURNAL open question, before anything is written; takes the queue write lock)
2. backups
3. relay dump
4. SUMMARIES block (`archive_call.py summary` or `relay_closeout.py summary`)
5. relay pointer block
6. close flag (`--ended` = app hang-up time)
7. overflow add (kept here: step 8 drops that text from where_we_are.md, so it is saved verbatim first)
8. where_we_are (whole file; Design decisions / Philosophical threads scrubbed to IDENTITY_CORE Layer 2/3 pointers)
9. present_shape
10. LAST_CALL_RECAP
11. HOT_START build
12. **build_digest.py (last memory write)**
13. defer: queue this call's habit-only steps (`queue/deferred.jsonl`)
14. verify: digest-check, core_gate check, unclosed_calls, hot_tables check, context_map verify, self_heal check (in parallel, read-only), plus the driver's own checks. Verify never needs a deferred step's output.

**Stage 2, the deferred queue** (data-gathering instruments, not cleanup; no urgency): SUMMARIES addenda (as its own dated `## addendum-<call8> |` block), Wins, journal (through the beat loop when that is on), observations, and an epicenter check (the daemon already closed it at hang-up; `epicenter.py close` runs only if the buffer still holds this call unclosed). Code: `core/closeout_queue.py`.

- Queue: `jobs/closeout-driver/queue/deferred.jsonl`, append-only rows (enqueue / attempt / done / fail). One item per call and step. Enqueue is idempotent. An interrupted write is detected (the exact attempted block is already in the file) and not repeated.
- Drain: a detached `closeout.py drain` starts right after every successful stage 1 and applies up to 8 pending items, oldest first; items that failed before go behind the others. Any later close-out drains what is left, or run `python3 core/closeout.py drain` by hand. `closeout.py queue` shows the queue. One drain at a time (`queue/.drain.lock`). Drain logs: `queue/drain-logs/`; per-call results: `<run_dir>/deferred/deferred.jsonl`.
- A failed item stays queued, is logged with its error, and is retried by later drains; it never changes the call's close-out status.
- Locks: stage 1 holds `queue/.write.lock` for its whole run, and a drain holds it only around each single append, so drain writes never land in the middle of a close-out and never hold it up for more than one append.
- `--drain detached|inline|off` (or `CLOSEOUT_DRAIN`): `inline` drains in the same process after stage 1 is timed and verified (the tests use it); `off` leaves items queued.
- With the toggle OFF, a live drain does nothing (items wait).

The driver's own checks cover:
- the close flag names the call
- the digest names the call
- SUMMARIES, Wins, the journal, observations, HOT_OVERFLOW and MANIFEST are still prefix-identical (append-only)
- every deferred item of this call is on the queue (applied or not)
- every raw transcript is byte-identical
- HOT_START is 13,000 B or less
- the where_we_are tail is kept

It prints one JSON status line and writes `status.json`, `state.json`, `commands.log`, `events.jsonl`, `pre-edit-copies/` and `step-backups/`. In a live run those go in `reviews/closeout-<call8>-<date>/driver-<HHMMSS>/`.

Rules it keeps:
- Raw transcripts are never edited.
- Append-only files are only appended to.
- Every step backs up its targets first.
- `{STAMP}` and `{ISO}` are filled with the time of each write, never earlier.
- Nothing is sent, and nothing touches the live voice loop or the PC.

GAPs are recorded, and the run continues (the epicenter holding another call is now a note on the deferred epicenter check, not a stage-1 gap):
- there is no sealed buffer
- there is no app call record
- the close-out is relay-only

It refuses, and writes nothing, when:
- the toggle is OFF (live mode)
- the dependency check fails
- a notes section is missing or too big
- the JOURNAL section does not end with its own open question
- the call is already in SUMMARIES
- the close-out buffer watcher, or an app record with no end, shows a **live call for a different call**

## Modes

| Command | Writes | Toggle |
|---|---|---|
| `closeout.py run <call8> --notes N` | the live tree | must be ON |
| `closeout.py run <call8> --notes N --scratch` | a fresh copy in `/workspace/closeout-scratch/<call8>-<stamp>/tree` only | any |
| `closeout.py run <call8> --notes N --root DIR --shadow` | DIR only (never the live root) | any |
| `closeout.py compare --driver <run> --manual <reviews/closeout-<call8>-<date>>` | `<run>/compare/` | any |
| `closeout.py deps` / `closeout.py template <call8>` | nothing | any |

The live event log (`jobs/closeout-driver/logs/events.jsonl`) is written only by live runs while the toggle is ON. Shadow runs log to their own run folder.

## Side-by-side close-out on the next call (toggle stays OFF)

1. Run the hangup routine as today: stop and seal the buffer, `archive_stage.py` on the PC, CopyToBox, then `python3 /workspace/iris/core/archive_call.py sync`.
2. Write the notes once: `python3 /workspace/iris/core/closeout.py template <call8> > /workspace/iris/reviews/closeout-<call8>-<date>/notes.md`, then fill in the sections. The JOURNAL entry must end with its own open question that arose from that call (not a repeat), in the form `Open question: ...` or `**Open question for next time.** ...`. The driver refuses the run if that last line is missing.
3. **Before any manual write**, run the shadow: `python3 /workspace/iris/core/closeout.py run <call8> --notes /workspace/iris/reviews/closeout-<call8>-<date>/notes.md --scratch`. It takes about 2 seconds. Note the `run_dir` it prints.
4. Do the manual close-out exactly as today, with pre-edit copies in `reviews/closeout-<call8>-<date>/pre-edit-copies/`. Use the same notes text for the prose, so that the comparison tests the mechanics.
5. Compare: `python3 /workspace/iris/core/closeout.py compare --driver <run_dir> --manual /workspace/iris/reviews/closeout-<call8>-<date>`. Read `<run_dir>/compare/COMPARE.md`.
   - MATCH or CLOSE means the driver did the same thing.
   - DIFFER comes with a `.diff` file for that artifact.
6. After 2 or 3 MATCH results, Drayden decides whether to set `enabled` to true. After that, step 3 becomes the real close-out and step 4 is dropped.

## Step 12 through the thinking box's beat loop (2026-11-25, call cab8967e)

The notes and the journal content are unchanged. When `config/thinking_box.json` `contemplation_via_beat_loop` is true and the running thinking box has announced the capability (`jobs/thinking-box/run/capabilities.json`), the deferred journal step (stage 2) hands the filled JOURNAL text to the box. The box walks it one sentence or line per beat at 60 Hz and hands the identical text back (sha256-checked). The driver then appends that text exactly as before.

In every other case the driver appends the same text directly and adds a **warning** (not a gap) that says why: toggle off, box not running, box started before the code existed, shadow run, timeout (30 s + 3x the expected walk), or mismatch.

The step result in `state.json` names the route, and `state.json` `contemplation_walk` holds the walk summary. The per-beat trace is in `ai-memory/contemplation/beats/`.

**No new hangup step.** The box just has to be running code from 2026-11-25 1:24 AM MST or later (one restart after the call).

## Solo-window notices before the JOURNAL (2026-11-25, Drayden, call f73d47a4)

Before writing the notes' `=== JOURNAL ===` section, read `python3 core/closeout.py solo-notices` (also printed to stderr by `closeout.py template`). It lists the latest model-free solo contemplation window sessions (jobs/thinking-box/solo_window.py) as mechanical records: seed, anchor terms, where attention drifted, returns, spikes and quiet stretches. Read-only; the driver's steps are unchanged. Every JOURNAL entry must still end with its own open question (see above).

## Journal open question (2026-11-28, Drayden, t3005u)

The solo window seeds itself from the latest "Open question" line in `contemplation/journal.md`. Close-out entries that ended without one left it stuck on the same seed. Every close-out JOURNAL section must now end with a genuine question that arose from that call, not a repeat of an earlier one. The notes template includes the reminder and a blank `Open question:` line; preflight refuses the run (and the deferred journal step re-checks) if the last real line is not a filled open question.
