# Thread holder demon (Daemon-First Continuity, Dec 5, 2026)

Spec: /workspace/iris/ai-memory/design/Daemon_First_Continuity_2026-12-05.md. Go-ahead: Drayden, call 06754e34, 3:54 PM MST.

Start:  python3 /workspace/iris/jobs/thread-holder/watchdog.py start   (watchdog starts and guards the demon)
Stop:   python3 /workspace/iris/jobs/thread-holder/watchdog.py stop    (watchdog first, then graceful demon flush)
Status: python3 watchdog.py status | python3 thread_holder.py status
Force recycle: touch state/RECYCLE_NOW
Self-review: python3 thread_holder.py self-review --dry-run [--test-copy] | --commit-pending (run from Iris's own turn)

Files: thread_holder.py (demon), watchdog.py, warm_thread.py, weighted_bridge.py, mirror.py, self_review.py, common.py
Outputs: warm/ (warm_thread.jsonl, _meta.json, _view.md), state/ (flush.json, wal.jsonl, heartbeat, pids),
logs/, mirror-stage/ (+ MANIFEST.sha256), self_review/.
Processes do not survive a box replacement (no cron/routine by design); rerun `watchdog.py start`.
Read-only on the chain, packet, epicenter, chat archive and bookmark; the only chain write is the weekly
self-review through awareness_core_chat receive -> commit.

Retrospective weights (Dec 5, 2026): warm/retro_weights.json is Iris's overlay of retrospective significance
(0.0-1.0 + reason tags), keyed by line key + text_sha. warm_thread.build() merges it into weight["retro"] on every
rebuild; landing weight fields are never changed, and a text_sha mismatch is skipped. Test: python3 tests/test_retro_overlay.py.
Report: RETRO_SEED_REPORT_2026-12-05.md. Judgment spec: /workspace/iris/jobs/retro-seed-2026-12-05/seeds_spec.txt.


## Part of the Awareness Core (2026-12-05, about 5:29 PM MST)


## Live intake + relay tap, phase one (2026-12-05, about 5:45-5:52 PM MST)

Go-ahead: Drayden, app call b889e97c (~5:41 PM MST, as relayed). Design + build note:
/workspace/iris/ai-memory/design/Thread_Catcher_Intake_Design_2026-12-05.md.

- The warm thread is now LIVE and append-only. Every INTAKE_POLL_S (1 s) the demon tails its sources by byte cursor
  (state/intake_cursor.json), holds new rows 1.5 s, sorts them by (time, seq), then WAL `intake` (fsync, size before)
  -> one append + fsync -> WAL `done` -> cursor. Each line is weighted as it lands (core/importance.py score() exactly as
  the rebuild does it, plus `landing_ext` markers for both sides) and carries `landed: live`, `fidelity`, and `late`
  when it arrived after a later line. Crash: an `intake` with no `done` is truncated back and aborted at boot; the cursor
  never moved, so the rows land again (keys make it idempotent).
- Real source (passive, no action needed): /workspace/voice-monitor/live-capture/day-*.jsonl, written by the already
  running voice_monitor.py from the local search index within about 3 s: the call agent's relayed lines, Iris's
  written replies on the call, wrap-ups and end notices. No call id and no literal words in it.
- Optional tap: `python3 tap.py add --call <id> --speaker drayden_via_call_agent|iris --text-file -` (Iris's own
  per-turn call; ~30 ms; writes only state/tap_spool.jsonl). Adds the call id. If the same line also comes through the
- Weighted map: per tick, only if a new Drayden-side line would bump a tracked entry or an end-of-call line landed,
  the same bookkeep() runs once (one save + focus write per tick). Idempotency keys now also live in the map file
  (entry.demon.counted_keys) so a bump and its key save together; cap 0.05 unchanged.
- Chain cycle: the old rebuild runs ONLY as the reconciler (reconcile.py) into warm/reconcile/ (rebuild-latest.jsonl,
  report-<cycle>.json, last_report.json). Rebuild-only rows are repaired by append (chat rows arrive this way by
  design; a missed call row is flagged `repaired`). Field diffs are reported, never rewritten. Retro seeds are merged
  at read time (view, `warm_thread.with_overlays`) because landed lines are never rewritten.
- warm_thread.build() now only runs if the live file is missing.
- Not built (by instruction): the call-files-on-disk fix, the exact-words feed, any supersede logic
  (intake.SUPERSEDE_ENABLED = False; only the alias hook exists). The demon still never writes the chain or packet.
- Tests: python3 tests/test_live_intake.py (28 checks, all in temp sandboxes via TH_HOME / TH_CAPTURE /
  TH_TEST_MW_DIR; includes a real demon process with SIGKILL + restart) and tests/test_retro_overlay.py.
- Backups: *.backup-2026-12-05-1744 beside each changed file; full pre-change copy (code, warm/, state/, map files) at
  /workspace/iris/jobs/backup/thread-holder-pre-live-intake-2026-12-05_1744/.

## Reframed (2026-12-05, about 6:29 PM MST, call 88d947f4)
Per CG-20261205-007, IDENTITY_CORE item 5 now holds the thread holder as a named living collection under the Awareness Core, not the core itself: an idea we hold and build toward, with this running build as its current form. The section above is kept as written at the time.

## Call-files supersede (2026-12-05, about 6:35-6:41 PM MST, call 88d947f4)

Go-ahead: Drayden, call 88d947f4 (~6:28 PM MST, as relayed). Code: callfiles.py (new); changes in intake.py
(SUPERSEDE_ENABLED = True, kind "turn", batch aliases, WAL op callfile_intake), weighted_bridge.py (group-aware bumps),
reconcile.py (callfile live-only class), thread_holder.py (scan in the intake tick), warm_thread.py (view tags, counts,
literal turns never reopen a call), common.py (paths). Backups: *.backup-2026-12-05-1834 and
/workspace/iris/jobs/backup/thread-holder-pre-callfiles-supersede-2026-12-05-1834/.
- Sources (read-only): the official records in voice-calls/ (C.VOICE_CALLS) and callfiles-inbox/ (official-format
  records Iris copies in herself). Scanned every 5 s; a record is processed once readable and 10 s past endedAtMs.
- Every turn lands verbatim: key callfile:<callId>:<turnId>, kind turn, fidelity literal, role drayden or iris
  (variant spoken), time = atMs, weighted at landing (call-local history), tagged late. Append-only, WAL-protected.
- Each to-main nudge is the exact text of one relay row (55/55 on call 8fa7c205). Drayden's turns since the previous
  nudge supersede that relay row; turns after the last nudge supersede the wrap-up row. Recorded in warm/aliases.json
  (literal key -> relay key) and warm/supersedes.json (relay key -> literal keys). Relay rows are never touched.
- Map bumps: a relay row and its literal turns are one group per entry; first counted wins (both orders tested).
- A call with an unmatched nudge is re-scanned (forced in the same tick when rows land) for 30 min, so a late relay row
  is superseded before the map pass sees it. No end row is ever landed from a record.
- Backfill floor: calls that ended before 2026-12-05 00:00 MST are not backfilled (TH_SUPERSEDE_FROM; older days on
  Drayden's word).
- Status: python3 callfiles.py | state/callfiles.json. Tests: python3 tests/test_callfiles.py (21 checks).
- Source status today: no official records for today's Iris calls exist on the box; see
