# Epicenter buffer: usage (phase 1, box and relay only)

Built: November 19, 2026, about 1:46 PM MST, at Drayden's go on voice call efafef42.
Live wiring: November 19, 2026, about 2:38 PM MST, voice call 299d0f81 (Drayden approved open question 2, and Q9/Q6 wiring).
Design: `ai-memory/design/Epicenter_Buffer_Design_2026-11-19.md`. Script: `/workspace/iris/epicenter.py` (standard library only, no network, no key). Tests: `tests/test_epicenter.py`.

## What it is

A small resident file, `ai-memory/hot/epicenter.md`, that holds the last 10 exchanges (20 entries, 4,800-byte cap, about 1,100-1,200 tokens; Drayden up to 500 characters per entry, head 120 + tail 370; Iris her first and last sentence, up to 320 characters; since the 2026-11-28 load-in redesign, call 77659293; was 3 exchanges / 6 entries / 2,048 B / 280 characters) and a focus header with four fields (topic, open, waiting, owed). The script copies, redacts, trims and anchors turn text. It never writes prose. Only Iris writes the focus header, and only when the focus changes. Depth is pointed to by id (`->cm29`) and never copied. An evicted entry leaves one pointer line, with no text, in `ai-memory/warm/epicenter_ledger.jsonl` (append-only, never loaded at call start).

## The command each turn (box, during a call; now automatic, see the daemon section; manual fallback)

During every call, at the start of handling each relayed turn, run this once. It commits my last reply, adds the new turn, evicts, writes the file atomically and prints the buffer. Writing and re-reading happen in one command:

    python3 /workspace/iris/epicenter.py turn --call <call8> --in "<relayed text>" --prev-reply "<what I said last turn>"

Add `--focus "topic | open | waiting | owed"` only when the focus changes (limits 80/120/120/80 characters; a field over its limit is refused, not trimmed). Use `--prev-state cut` if my last reply was cut off. Use `--speaker Other` for another person's turn, which is stored only as `Other (not stored)` with an anchor. On an interruption, follow design section 9 (center-point recovery): read the focus line for what Drayden was waiting on, restate only the last full Iris turn that was cut off, and go back to his thread.

Other commands:

- `reply --call <id> --text "..." [--state pending|spoken|cut]` stages my reply. A pending reply becomes spoken on the next turn.
- `focus --call <id> --focus "a | b | c | d"` sets the header by itself.
- `read [--call <id>]` prints the buffer if it is fresh. Exit code 1 means skipped, and the digest is the authority. It skips when the buffer is for a closed call (`last_call_closed.json` or a relay with `# Ended`), for another call, or was last updated more than 10 minutes ago. `--show` prints it anyway, flagged.
- `turn --relay <relay or PC log>` ingests turns after the stored cursor from a file, opened read-only. Used for dry runs and a later PC sidecar. Fragments are merged with `post_interaction_capture.parse_turns`, which is imported unchanged. Tool, system and harness rows are skipped.
- `init` writes a clean empty buffer. Do not run it on a live or useful buffer; it wipes the file. `close --call <call8>` stamps `state closed`. Since the two-stage close-out (2026-11-28, call 77659293) it is no longer in the critical close-out order: the daemon closes at hang-up, and the close-out's deferred queue only checks, running `close` when the live buffer still holds that call and is not closed (never a restamp of a closed buffer). `build_digest.py` stays LAST.
- `open --call <call8>` starts a live buffer for that call without adding a turn. It is idempotent if the buffer is already live for that call. A different call is ledger-pointed and replaced. Wired from the call-start-watcher notify path only when `epicenter_open_at_notify` is on (shipped OFF).
- Close-out helper (shipped OFF): `python3 /workspace/iris/jobs/epicenter-lifecycle/close_and_snapshot.py <call8>` closes only a matching buffer and packages `snapshot_<call8>.txt`. A mismatch is recorded as a gap; the wrong buffer is not closed. See `/workspace/iris/reviews/midcall-helpers-2026-11-24/HOW_TO_ENABLE.md`.

## Rules the script enforces

- Atomic write (temp, fsync, `os.replace`), one `epicenter.md.prev`, and a lock file `.epicenter.md.lock`.
- Trim: Drayden turns keep the first 60 and last 200 characters with ` [cut] `. Iris turns keep the first and last sentences. Over the byte cap, the oldest entries become `[see anchor]` first. The newest exchange is never cut below the 280-character rule.
- Redaction at write time covers email addresses, SSN patterns, account and card numbers (9 or more digits, or an "account number ..." phrase), and passwords, passcodes and PINs.
- Echo: a Drayden line matching an Iris line within 10 seconds is dropped. PC-format logs also go through `perception_flag.echo_lines`, imported unchanged.
- Overlap: turns are ordered by start time, with log order breaking ties, and marked `overlap`. Merging never crosses a change of speaker.
- Text only. No audio or voiceprints. Raw transcripts and relays are read-only. Nothing is mirrored per turn.

## Automatic per-turn refresh (daemon, wired 2026-11-27, call e478032b)

`jobs/epicenter-daemon/epicenter_daemon.py` (stdlib only, no model, no API, no network) keeps the buffer current without Iris running anything. It tails the voice monitor's live capture (`/workspace/voice-monitor/live-capture/day-YYYY-MM-DD.jsonl`, read-only: each relayed request and each spoken reply lands there within seconds) and applies every new item with the same functions, lock and rules as `turn` and `reply` (copy, redact, trim, evict, 4,800 B cap; seeds the last 20 items on start). Replies in one relay thread merge into one Iris entry. The focus line is derived by simple word counts (topic = most frequent content words in the last three Drayden entries; open = first clause of the latest ask; waiting/owed from who spoke last). A focus Iris sets by hand differs from the daemon's last write and is then never overwritten for that call.

- Closed copy (2026-11-27, call 71ad9f5e): at hang-up the daemon writes the closed buffer to `ai-memory/hot/epicenter_closed/<call8>_<YYYY-MM-DD-HHMMSS>.md` (atomic, never overwritten) *before* the lock is released, and updates `hot/epicenter_closed/LATEST` (pointer: path, sha256, bytes) plus `hot/epicenter_closed/latest.md` (readable copy of the same text). A new segment will wait, and will not start_call, until that dated copy is on disk. Close-out and HOT_START should follow the LATEST pointer; do not add the closed copy to the call-start read batch. Check: `python3 jobs/epicenter-daemon/epicenter_daemon.py last-close` (field `copy`).
- Hang-up close: the `The call ended` live-capture item closes the buffer (renaming to the real id from the voice-calls JSON when that file appears). Fallbacks: the call file alone (it is written at hang-up, often within a second of the notice), or 15 minutes with no new live-capture item. After hang-up, `python3 jobs/epicenter-daemon/epicenter_daemon.py last-close` (or `status`, field `last_closed`) shows the id, reason and time. Since 2026-11-28 (two-stage close-out) this is the close; `closeout.py` only re-checks it later from its deferred queue.
- Mid-call id: `set-call <8hex>` also writes a drop for the call-start watcher (it cannot see a call id mid-call).
- Call id: the capture carries none. `epicenter_daemon.py set-call <8hex>` labels the buffer for this call. Without it the buffer uses a provisional `p<seq>` id; at the `The call ended` item the daemon finds the voice-calls call file whose end time matches, renames the buffer to the real id and then closes it (state closed), so `closeout.py` / `epicenter.py close --call <call8>` finds a matching buffer.
- Close order: the daemon closes at the call-ended notice, before any close-out runs `build_digest.py` (which stays LAST). The close-out's deferred epicenter check then finds it closed and runs nothing (no restamp).
- A new call (first item after an end notice, or a gap over 45 minutes) ledger-points the old entries and starts a fresh buffer.
- While a call is live and the capture is advancing, a quiet spell re-saves the buffer unchanged every 5 minutes so it does not read as stale after 10 minutes.
- Run: `python3 /workspace/iris/jobs/epicenter-daemon/epicenter_daemon.py start|stop|status|once|set-call`. Auto-start: a line in `~/.bashrc` (same pattern as the voice monitor; starts when a box shell starts, never a second copy). Heartbeat: `jobs/epicenter-daemon/state/heartbeat.json`. Log (ids and counts only, never text): `jobs/epicenter-daemon/logs/daemon.log`. Tests: `jobs/epicenter-daemon/tests/test_epicenter_daemon.py`.
- The manual `turn` command above stays as the fallback when the daemon is down. The Q4 note below (IrisCall / live voice loop) is unchanged: the daemon reads what the voice monitor captured; it does not touch the voice loop, the PC or the audio cortex.

## Still not wired (not approved)

- Q4: the live voice loop and IrisCall do not use the buffer. That needs a separate discussion with Drayden.
- Phase 2: no PC sidecar, and nothing on the PC.

Wired 2026-11-19, about 2:38 PM MST, call 299d0f81: the call-start read plan in MEMORY_BOOTSTRAP.md loads `hot/epicenter.md` as the ANCHOR (2,048 B cap then; 4,800 B since 2026-11-28), side by side with HOT_START and the digest; `hot_tables.py` READ_PLAN agrees. `epicenter.py close --call <call8>` is in the close-out order, immediately before `build_digest.py`.

## Load-in redesign (2026-11-28, about 10:20 PM MST, call 77659293)
- 10 exchanges, 4,800 B, recent_turns folded in (the per-turn shadow packet no longer carries recent_turns). FOCUS line kept.
- Rule-based importance tags (core/importance.py, no model): a Drayden entry that the fixed word rules rate high or medium carries
  ` imp:high:decision,open_ask` inside its [relay ...] bracket, with a legend line saying the tags are Iris's inference.
- The daemon seed default is now 20 items (EPICD_SEED), so a restart rebuilds 10 exchanges.
