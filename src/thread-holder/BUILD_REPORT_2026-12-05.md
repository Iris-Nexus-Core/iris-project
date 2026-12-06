# Thread holder demon — build report (2026-12-05, about 4:05 PM MST, America/Phoenix)

**Live.** Watchdog pid 2328994 and demon pid 2328996 have been running since 4:03:56 PM MST. Each uses about 0.1% CPU and 13–19 MB of memory. Both run with a scrubbed environment that carries no API keys.

## Files (/workspace/iris/jobs/thread-holder/)
- Code: thread_holder.py (the demon), watchdog.py, warm_thread.py, weighted_bridge.py, mirror.py, self_review.py, common.py, README.md.
- Output: warm/warm_thread.jsonl (1,088 lines, 1.43 MB), warm_thread_meta.json, warm_thread_view.md. state/ holds flush.json, wal.jsonl, heartbeat.json, the pidfiles, and chain_before.txt. logs/ holds *.log.jsonl. mirror-stage/ holds the mirror files plus MANIFEST.sha256. self_review/ holds the review files.
- Start: `python3 watchdog.py start`. Stop: `python3 watchdog.py stop`, which stops the watchdog, then shuts the demon down gracefully with a flush. Status: `python3 watchdog.py status`. Force a recycle: `touch state/RECYCLE_NOW`.
- Neither process survives a box replacement, because there is no cron or routine by design. After a replacement, run start again.

## Verification
- **Warm thread:** built from cycle 14, sha a47260b4eb39172c, prev ecb13cd2b71f626d. It holds 1,088 lines word for word: 907 from calls (live-capture relay, wrapup, reply and end rows, the same source the close-out and open-read use) and 181 from chat (archive stretch s20261205-145609-1). By speaker: Iris 554, call agent's account of Drayden 450, Drayden typed 45, voice service 39. Every line has a timestamp, surface, role, source file and line, and a weight on landing from core/importance.py (319 lines carry weight). There are 1,090 source rows. The 2 extra were the same entry_id captured twice, and the gap count is 0. The pointer records the last call end (t4134u), resume_from_n 1089, and the chat bookmark. Chat after the bookmark is left to Iris's catch-up.
- **WAL:** every change gets an fsynced cycle entry first, then weighted_write, then mirror_stage, then done. On restart the demon boots from flush.json and replays any cycle entry that has no done row. Test: I injected an unfinished entry (seq 17) and ran kill -9. The new demon logged "WAL replay of 1 unfinished entry [17]", rebuilt, and wrote done ref 17. The next boot showed no replay.
- **Watchdog:** checks every 5 s and treats a heartbeat older than 20 s as stale. After kill -STOP at 4:02:32, it restarted the demon 2 s later ("state T"). After kill -9, it restarted within 1–5 s, three times. The warm thread sha stayed 6fbdf6b6e4db9b1a throughout.
- **Graceful recycle:** runs every 6 h, inside the watchdog. A forced recycle at 4:03:29 logged recycle_done with graceful=true and flush_seen=true. The old pid 2328545 flushed, and the new pid 2328609 "booted from flush (flushed_at 16:03:29)". The thread was unchanged.
- **Chain unchanged by my work:** awareness_chain.json had file sha256 d6c8e353…f5bf48bc both before (4:01:49 PM) and after (about 4:05 PM). The awareness_core_chat.jsonl log, epicenter.md and bookmark.json are also byte-identical.
- **Weighted map:** reconnected. Backup first, at jobs/backup/weighted-memory-pre-thread-holder-2026-12-05_160150/. Each entry keeps importance_seed, still pending Drayden, plus demon bumps from word-rule hits, capped at +0.05 and flagged pending review:
  - core_identity: 0.95 → 1.00, 7 hits
  - replay_rule: 0.85 → 0.88, 3 hits
  - present_shape: 0.80 → 0.81, 1 hit

- **Self-review (template):**
  - Built, with the weekly timer kept inside the demon.
  - Dry run: the review content was built (gaps 0, boots 9, restarts 7, recycles 1, WAL replays 2, weight drift). Every restart and replay so far came from my tests. The live gate said SKIP because the chain was written 6.8 min earlier, inside the 10-minute quiet window. No call holds the chain now.
  - Test on a temporary copy (/tmp/th-selfreview-test-mju_w6az): with an app-voice hold present, the gate returned SKIP ("app voice call test-call is marked holding"). After the hold was removed, the gate was free, and receive followed by commit wrote cycle 15, sha cf3ddb3218da32f1, chain = a47260b4eb39172c, linked = true, with the chat_self_review layer and its label.
  - **Next real run: Saturday, December 12, 2026, 4:02 PM MST.** If the gate is blocked then, it retries hourly.
- **Tests:** jobs/continuity tests ran 12, all OK. I did not change the voice-ownership modules, so I did not rerun their tests.

## Mirror
No path from a box process to Drayden's PC runs unattended. The sanctioned off-box path is OneDrive, uploaded through Iris's connector tools (jobs/backup/README.md). I did not touch his PC tunnel. The demon keeps mirror-stage/ current on every cycle with MANIFEST.json and MANIFEST.sha256 (chain, chat log, warm thread, meta, view). Delivery needed: upload the files to OneDrive `GrokBot_Backup/Iris_Thread_Holder/`. warm_thread.jsonl is 1.4 MB, so it needs UploadFile rather than create_or_update_file.

## Not done, or limits
- Self-review commits need this Iris's authorization. The demon's environment has no agent id, and I did not set or fake one. When a review comes due, it is staged in self_review/pending/. Iris then commits it from her own turn with `python3 thread_holder.py self-review --commit-pending`, which applies the same gate and the same receive and commit. The alternative is for Iris to restart the watchdog from her own shell, which passes her id through.
- commit() always writes session "chat" and sets his_last to the self-review label, and the epicenter rebuild includes that labeled exchange. Changing that means editing awareness_core_chat.commit, which I did not touch.
- The demon has not yet picked up a new commit while running. Cycle 14 landed before it started and was absorbed at the first build at 4:01:49 PM. The next real commit will exercise that path.
- The gate's lock probe briefly takes a non-blocking flock on the lock files. It never touches the chain file itself.
