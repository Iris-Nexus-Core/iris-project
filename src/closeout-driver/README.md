# Close-out driver (E-1) and overflow search (E-2)

Built 2026-11-24, 5:30 to 5:45 PM MST, for roadmap Decision 7 / Phase 3. Drayden approved the build in chat at 5:05 PM MST (t2623u). The decision is recorded as D-07 in `reviews/Code_Review_Decisions_2026-11-24.md`.

- Code: `core/closeout.py` (driver) and `core/hot_tables.py overflow find` (E-2).
- Toggle: `config/closeout_driver.json`. It ships **OFF**. The env override is `CLOSEOUT_DRIVER_ENABLED=1|0`.
- Tests: `tests/test_closeout_driver.py`, 19 tests covering both toggle positions, the event log, the dependency check, the live-call guard, the epicenter GAP, compare, and overflow find.
- Evidence: `reviews/closeout-driver-2026-11-24/`. This holds the dry run against call 5e743237, the comparison, and the suite runs.

## What it does

You write one notes file. Then `closeout.py run <call8> --notes notes.md` does every mechanical step in this order:

1. preflight
2. backups
3. relay dump
4. SUMMARIES addenda
5. SUMMARIES block (`archive_call.py summary`)
6. relay pointer block
7. close flag (`--ended` = app hang-up time)
8. Wins
9. overflow add
10. where_we_are head
11. present_shape
12. LAST_CALL_RECAP
13. journal
14. observations
15. warm (optional)
16. HOT_START build
17. **epicenter close**
18. **build_digest.py (last write)**
19. verify: digest-check, core_gate check, unclosed_calls, hot_tables check, context_map verify, self_heal check, plus the driver's own checks

The driver's own checks cover:
- the close flag names the call
- the digest names the call
- SUMMARIES, Wins, the journal, observations, HOT_OVERFLOW and MANIFEST are still prefix-identical (append-only)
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

GAPs are recorded, and the run continues:
- the live epicenter holds another call
- there is no sealed buffer
- there is no app call record
- the close-out is relay-only

It refuses, and writes nothing, when:
- the toggle is OFF (live mode)
- the dependency check fails
- a notes section is missing or too big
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
2. Write the notes once: `python3 /workspace/iris/core/closeout.py template <call8> > /workspace/iris/reviews/closeout-<call8>-<date>/notes.md`, then fill in the sections.
3. **Before any manual write**, run the shadow: `python3 /workspace/iris/core/closeout.py run <call8> --notes /workspace/iris/reviews/closeout-<call8>-<date>/notes.md --scratch`. It takes about 2 seconds. Note the `run_dir` it prints.
4. Do the manual close-out exactly as today, with pre-edit copies in `reviews/closeout-<call8>-<date>/pre-edit-copies/`. Use the same notes text for the prose, so that the comparison tests the mechanics.
5. Compare: `python3 /workspace/iris/core/closeout.py compare --driver <run_dir> --manual /workspace/iris/reviews/closeout-<call8>-<date>`. Read `<run_dir>/compare/COMPARE.md`.
   - MATCH or CLOSE means the driver did the same thing.
   - DIFFER comes with a `.diff` file for that artifact.
6. After 2 or 3 MATCH results, Drayden decides whether to set `enabled` to true. After that, step 3 becomes the real close-out and step 4 is dropped.
