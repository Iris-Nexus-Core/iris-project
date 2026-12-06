# Mid-call rolling-summary follower: build notes
Built 2026-11-27, ~8:51–9:02 PM MST, after Drayden said "make it happen" at the end of call e478032b (8:51 PM MST).

## What changed
- NEW `jobs/rolling-follower/rolling_follower.py`: a tiny stdlib follower that tails the same voice-monitor live-capture the epicenter daemon reads (`/workspace/voice-monitor/live-capture/day-*.jsonl`, read-only). It does not edit the epicenter daemon or `core/epicenter.py`.
- Every 10 spoken items (relay or reply) it writes a turns file and runs `ai-memory/rolling_layers.py update --turns-file` under `warm/rolling/.layers.lock`, shared with close-out (`build_digest.py`), so the two never write `hot/` at the same time.
- At call end it stops writing; the final official extract stays close-out's job.
- Call id is read (not written) from the daemon's published state, a live `epicenter.md`, a reconciled capture row, or a matching voice-calls file. Spoken items are held until an 8-hex id is known. Post-call chat does not start a segment unless the epicenter is already live or an un-ended call file exists.
- Auto-start: `~/.bashrc` (backup `~/.bashrc.backup-2026-11-27-2100-pre-rolling-follower`) and a peer in `jobs/box-keepalive/ensure_daemons.py` (backup `ensure_daemons.py.backup-2026-11-27-2100-pre-rolling-follower`). Off switch: `rolling_follower.py stop` (writes `DAEMON_STOP`).
- Tightened extract rules in `ai-memory/rolling_layers.py` (backup `rolling_layers.py.backup-2026-11-27-2055-pre-midcall`):
  - Decisions: long musings that only contain "do it" / "that's fine" are dropped; "I'll do it" / "you could do it" are not directives; "make it happen" and "shut the old one off" still count.
  - Official close-out supersedes mid-call live-feed lines for that call (pinned kept).
  - Secret filter no longer treats dashed UUIDs/filenames as tokens; remaining secret-looking spans are redacted rather than aborting a build.
- Tests: `cd jobs/rolling-follower && python3 -B -m unittest tests.test_follower` (rules, completion, e478032b replay). All passing.

## Coordination with IRI-88
The close-out worker wrote the live layers at 9:00:43 PM MST (`build_digest.py` for relay-e478032b, 305 turns, 25,161 B). The shared lock was used. This job did not write live `hot/` during that close-out. Replay and rule tests used sandbox directories only.

## Replay of e478032b (live-capture, sandbox)
From 8:09 PM through hangup, 52 spoken turns, checkpoints every 10:

| Spoken items | Total bytes | ~tokens |
|---|---|---|
| 10 | 11,371 | ~2.8K |
| 20 | 17,585 | ~4.4K |
| 30 | 18,711 | ~4.7K |
| 40 | 18,636 | ~4.7K |
| 46 | 19,584 | ~4.9K |

"make it happen" is in the turns file (wrapup, after the end notice). Mid-call updates stop at end; a sandbox official close-out of e478032b on top of 7af6abd8 then measured 26,072 B (~6.5K tokens).

Live layers after IRI-88's official close-out (9:00:43 PM MST): 25,161 B (~6.3K tokens). The old digest (now on disk, not loaded) is 9,234 B.

## Tightening, as measured in sandbox on 7af6abd8
The noisy musings ("the reason I do it", "can't help me do it") and in-thread "can you summarize" / "please slow down" no longer enter a fresh extract. Real directives survived: "Shut the old one off. Make this one the thing.", the <PC_USER>-account "that's fine", "build that for me", "Going with that.", "make it happen". A unit test retires "build that for me" when a later turn says the conversion "is built and now live".

The live close-out file still contains some older 7af6abd8 lines that were extracted at 8:46 PM under the earlier, noisier rules. Those were not rewritten after close-out finished.

## Unproven / risks
- Mid-call updates during a *future* live call are the first real production test. Replay proved the path on e478032b's record. The follower is running (idle for a real 8-hex id).
- After e478032b ended at 8:51, the capture and the epicenter daemon opened a new live segment at 8:53 (provisional `p0008845`, no 8-hex id yet). The follower is holding those turns and has not written `hot/`. If that segment is post-call chat rather than a new voice call, it should stay unwritten until a real call id appears; if it is a callback, the first mid-call write waits for the id.
- Some official e478032b "decisions" are still weak (conversational "go ahead"). The keyword rules are better, not perfect.
- Combined two-call layers (~25K B, ~6.3K tokens) are larger than the 5K-token summary target; pinned and recent verbatim are on top of the two summary pages.
- A `--full` rebuild of 7af6abd8 under the new rules would clean leftover musings in the live state; not run after close-out, so the next call start still has those older 7af6 lines.
