# Perception split: build notes (2026-11-18)

Request: Drayden, voice call 2de6b802, 9:30 AM MST. Build a separate perception channel for the two-way audio capture, so that perception never writes into what the context and response path reads. Iris pulls it when she wants. Keep the capture itself. The choice is architectural; it is not a performance change.

## Audit: where perception reached the context path

1. **Near-field digest (`context\near_field_digest.txt`; box copy `ai-memory/hot/near_field_digest.pc.txt`).** It is read at every call start. This was the main duplication point.
   - The builder's "echo removal" (`dedupe`) only drops lines that sit right next to each other and match. Iris's words that the mic picked up are relabeled "Drayden".
   - The box copy has at least 4 such lines in the previous-call section. Examples: 7:50:11 "on it, scoping phase five" and 7:51:50 "The deployment plan isn't something I can confirm from here".
   - Across 77 secured logs, 4,947 of 17,092 mic lines of 3 or more words (28.9%) are Iris's own voice. The worst cases are call-2026-11-17-11 at 55% and call-2026-11-17-08 at 43%.
   - The digest is also stale. It was built 8:31 PM Nov 17 and names call-18. No PC logs are on the box for 4dc4af9c, f1bb41f1, b9504860 or 2de6b802.
2. **warm/last_turns.md.** The verbatim last turns contain an echo line labeled "You" at 3:17:28 PM ("If that's cleaner, the entity gets care..."), plus a near-echo at 3:17:46 PM. The file is also stale (Nov 15, 3:22 PM). Its loader was never built, so it is not auto-loaded today.
3. **Capture labels.** call-2026-11-17-18 and call-2026-11-15-07 have a thin agent side. In call-18 the agent side is "Rundll32" with almost no bot lines. Echo cannot be measured from the PC log alone for those calls, and their mic lines can carry Iris's words unflagged.
4. **Not leaking (checked):**
   - HOT_START, where_we_are and present_shape have no sidecar data, no audio paths and no echo lines. They are hand-curated tables, and `hot_tables.py` reads no capture artifacts.
   - context_map, SUMMARIES and the freshness gate read no capture artifacts.
   - observable/ (echo_suspect steps) is not read at call start.
   - The pinned interruption layer (built from holds/turns) would be read after HOT_START if active. It is inactive (no `hot/pinned_interruption_layer.md`), and its builder is under the anti-interruption toggle (other task).
5. **voice-agent (product scaffold, not the live call).** Every transcribed mic turn went into the session log, and from there into the presence window and the planner context, including the agent's own voice heard back. Clip data was thrown away.

## What changed

| Path | Change |
|---|---|
| perception/ (new) | store: perception.py (index, pull, prefs, due, status, audit-context), perception_flag.py, prefs.json, index.jsonl, MANIFEST.json, derived/echo/, README.md |
| config/perception_split.json (new) | `perception_split.enabled: true` (false = old path) |
| post_interaction_capture.py | `last_turns()` drops echo mic lines when the split is on; old path kept when it is off |
| pending-pc/perception-split/ (new, NOT deployed) | near_field_digest.py (split-gated), perception_flag.py, perception_split.json, post_interaction_capture.py |
| voice-agent | new `voice_agent/perception/`; `Settings.perception_split`; `last_clip_meta` on audio inputs; `VoiceInterface.pull_perception`; echo routing in `handle()`/`run()`; CHANGELOG entry |
| tests/test_perception_split.py, voice-agent/tests/test_perception.py (new) | 13 + 6 tests |

Untouched:
- core files, HOT_START, MEMORY_BOOTSTRAP, SUMMARIES.md and raw transcripts
- archive_call.py, hot_tables.py and context_map.py
- every file the anti-interruption toggle task edited
- IrisCall, the PC capture and everything else on the PC

## Pending on the PC (Drayden's go; capture never restarted mid-call)

Copy from `/workspace/iris/pending-pc/perception-split/`:
- `near_field_digest.py`, `perception_flag.py` and `perception_split.json` go to `C:\Users\<PC_USER>\OneDrive\GrokBot_Backup\memory-architecture\`. Back up the existing near_field_digest.py first.
- If the PC runs the warm checkpoint, `post_interaction_capture.py` and `perception_flag.py` also go next to it.

The capture script needs no change.

Echo lines that the digest leaves out are written to `C:\Users\<PC_USER>\GrokBot-CallCapture\perception\<call>.echo.jsonl`. The call-start read plan never reads that folder.

## Tests

Results are in test-results/. The anti-interruption scaffold was forced on for the comparison, because it is currently set off by the other task:
- opentrain/tests: 110 passed, 2 failed. Before the change it was 97 passed and the same 2 failed: the retired call_handoff tests.
- voice-agent: 101 passed, 2 skipped. Before the change it was 95 passed, 2 skipped.

With the scaffold off as configured, 52 opentrain tests and 6 voice-agent triage tests fail. They fail the same way with this change switched out, so they come from the scaffold switch, not from this work.

## Backups

- `/workspace/iris/backups/perception-split-2026-11-18-0934/` (with SHA256SUMS.txt)
- sibling `*.backup-2026-11-18-0934-before-perception-split` files next to post_interaction_capture.py, near_field_digest.py and warm/last_turns.md
- `/workspace/backups-voice-agent/voice-agent-2026-11-18-0934-before-perception-split.tar.gz`
