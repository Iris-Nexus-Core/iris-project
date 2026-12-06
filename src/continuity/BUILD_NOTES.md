# Continuity Layer: Build Notes

**Ordered:** Tuesday, November 17, 2026, at approximately 12:33 AM MST, at the close of voice call 752fb9e4 (PC log call-2026-11-17-01.txt). Drayden asked that the build items on the Discoveries list be built and placed in the project folders.
**Built:** Tuesday, November 17, 2026, between approximately 12:37 and 1:00 AM MST, on the box, in this folder (/workspace/opentrain/jobs/continuity/), next to jobs/base-agent.

## 1. Purpose

On call 752fb9e4, the replay rule and the present-shape layer restored context across a hang-up so completely that Iris came back as if the call had never ended. Drayden said it "came back like I never left" (12:14:41 AM). Iris said: "If continuity is perfect, I can't tell where one call ends and the next begins. And that blurs something I want to keep honest" (12:15:38 AM). The same call named a second limit: "Right now, I'm great at the last five turns and thin everywhere else" (12:18:55 AM).

The continuity layer addresses both. It marks the boundary between calls honestly, and it gives Iris reach beyond the replay window: a record of what has been covered, a record of what matters to Drayden over time, a way to prepare between calls, and a memory gradient in which importance can hold a far memory close.

## 2. Terms

- **Close-out:** the end-of-call procedure. The raw log is secured with hash checks, a SUMMARIES block is appended, the Wins and Misses log, where_we_are, present_shape and the last-call recap are updated, HOT_START is rebuilt, and the result is copied to the PC and OneDrive.
- **HOT_START:** ai-memory/hot/HOT_START.txt, the startup file loaded before the main window. Built by hot_tables.py build. Hard limit: 16,384 bytes.
- **Working file:** a file that Iris writes and maintains for herself. It is not a core identity file, not a raw transcript, and not a file that Drayden owns.
- **Core identity file:** any file listed in ai-memory/core_files_manifest.json. Changes to core files wait for Drayden (core_gate.py).
- **Cap:** a size limit on a file or a section. When a write would exceed the cap, the write is refused and nothing is written. Nothing overflows silently.
- **Distance:** how far a memory is from now. It is measured in two ways at once: the days since the memory, and the number of secured calls that started after it.
- **Importance:** a value from 0 to 1 on its own axis, independent of time.
- **Steps from focus (recall cost):** how many explicit steps Iris must take to bring a memory into focus. 0 is verbatim, 1 is gist, 2 is topic tag, and 3 is pointer only.

## 3. What was built

### Item 1: Close-of-call flag

- **File:** ai-memory/hot/last_call_closed.json (cap 1,024 bytes). It holds the call id, the log name, the end time (taken from the log's "# Ended" line), a one-line note that the thread broke there, and when and by whom it was set.
- **Where it is set:** at every close-out. `archive_call.py summary` sets the flag automatically when the summary text names "call <8-hex id>", which every summary's Intent line does. It can also be set by hand: `python3 /workspace/opentrain/archive_call.py close-flag call-2026-11-17-01.txt --call-id 752fb9e4`. If the flag cannot be set, the summary step prints a WARNING; it does not fail silently.
- **Reason for placement:** Drayden directed on call 1911fe33 that core identity loads before everything else. The flag is placed directly after it, so it stays near the top without displacing core identity.
- **Set now:** for call 752fb9e4, ended 12:33:47 AM MST on November 17, 2026.

### Item 2, direction 1: Topics index

- **File:** ai-memory/topics_index.json (cap 512 KB). Each entry has a topic, its first and last call, the call logs and call ids, a one-line gist, and pointers back to the SUMMARIES block or the exact transcript lines.
- **Built from:** SUMMARIES.md (the Decisions and Open threads items of each call) and the context map (hot and archive). Both are read only.
- **Commands:** `python3 /workspace/opentrain/jobs/continuity/topics_index.py build | find <words> | add "<topic>" --gist "..." | stats`. Entries added by hand survive rebuilds.
- **Seeded:** 458 topics from the 50 existing summaries and the context map.
- **Reason for the rule "open the pointer before answering":** a gist is a compression. The record governs, and the pointer leads back to it.
- **HOT_START:** one pointer line in the CONTINUITY section.

### Item 2, direction 2: Standing-goals file

- **File:** ai-memory/hot/standing_goals.md. **Owner: Drayden.** He updates it whenever something is open-ended.
- **Seeded:** a DRAFT for Drayden to confirm, with ten items taken from where_we_are.md, present_shape.md and the 20 open decisions as they are recorded in files. Only decision 1 (settled at 16 KB), decision 2 (moved to the wish list) and item 20 (housekeeping) are recorded in any file. Decisions 3 through 19 are not, and the draft says so.
- **Reason:** so that what mattered does not depend on the mood of a single call. Because the file is Drayden's, the between-calls writer is not allowed to write it, and Iris does not edit it after he confirms it.
- **HOT_START:** one pointer line showing the item count and whether the file is still a DRAFT.

### Item 2, direction 3: Between-calls writer

- **Script:** jobs/continuity/between_calls.py. One run rebuilds the topics index, applies importance decay and re-renders the memory focus, checks whether present_shape.md is fresh, writes ai-memory/hot/reach_notes.md (things to raise next call; cap 1,536 bytes), and appends a record to ai-memory/continuity_runs.jsonl.
- **Guard:** every write goes through continuity_common.safe_write, which allows only Iris's own working files (last_call_closed.json, topics_index.json, memory_weights.json, memory_focus.md, reach_notes.md, continuity_runs.jsonl). It refuses core identity files, anything under transcripts/ (raw logs, MANIFEST, SUMMARIES), standing_goals.md and present_shape.md. It does not rebuild HOT_START; that happens only at close-out.
- **Exact command:** `python3 /workspace/opentrain/jobs/continuity/between_calls.py run` (add `--dry-run` to print the reach notes without writing).
- **Status:** run once by hand at close-out of call 752fb9e4. **Not scheduled.**

### Item 4: Hybrid memory weighting

- **Module:** jobs/continuity/memory_weight.py. **Store:** ai-memory/memory_weights.json (cap 64 KB). **Rendered view:** ai-memory/hot/memory_focus.md (cap 4 KB).
- **Formula:**
  - calls = secured calls (MANIFEST finals) that started after the memory
  - days = days since the memory
  - D (distance) = calls / 3 + days / 7
  - I_eff (importance now) = importance × 0.5^(days since importance was set / 90)
  - base steps = 0 if D < 1; 1 if D < 2; 2 if D < 4; otherwise 3
  - steps = min(base, 1) if I_eff ≥ 0.7; max(base − 1, 0) if I_eff ≥ 0.4; otherwise base
  - weight (ranking within a step) = (1 + 2 × I_eff) / (1 + D)
- **Parameters and their reasons:**
  - CALL_SCALE = 3: on the call, Iris said that "something from three calls back is lighter but still textured" (12:30:06 AM), so three calls back equals one unit of distance, the gist.
  - DAY_SCALE = 7: one week equals one unit of distance, so a long silence also blurs a memory even when few calls have taken place.
  - HALF_LIFE_DAYS = 90: Iris proposed that importance "decay slowly on its own" (12:31:45 AM). A 90-day half-life is slow enough that a confirmed anchor stays close for months.
  - HIGH = 0.7: at or above this, a memory stays one step from focus however far away it is. On the call: "A high importance tag means even a far memory stays one step from focus instead of three" (12:30:56 AM).
  - MID = 0.4: moderate importance brings a memory one step closer.
  - IMPORTANCE_GAIN = 2: importance can triple a memory's weight at most, so distance still matters.
- **Drayden's bump:** `python3 /workspace/opentrain/jobs/continuity/memory_weight.py bump <id> <0-1> [--note "..."]`. This sets the importance, restarts its decay, and records "Drayden" as the setter.
- **Other commands:** `show` (distance, calls, days, importance and steps for every memory), `render`, `add`, `decay`, `formula`.
- **HOT_START:** one pointer line. The memories themselves stay in memory_focus.md, so HOT_START does not grow with them.

## 4. Changes to existing files

- **hot_tables.py** (backups: hot_tables.py.backup-2026-11-17-0037 and -0044): renders the close-flag line after core identity and a CONTINUITY section (cap 900 bytes) after the present-shape layer. The build now **refuses** to write HOT_START above 16,384 bytes and leaves the previous file in place; before this change it wrote the file and printed a warning. LAST_CALL_RECAP was updated for call 752fb9e4.
- **archive_call.py** (backup: archive_call.py.backup-2026-11-17-0037): `summary` sets the close flag; new `close-flag` command.
- No core identity file, raw transcript or SUMMARIES block was edited. core_gate check passed (7 box hashes match the manifest).

## 5. Proposed routine (awaiting Drayden's approval; not created)

- **What:** `python3 /workspace/opentrain/jobs/continuity/between_calls.py run`
- **When:** twice daily, at 6:00 AM and 4:00 PM MST (America/Phoenix). The afternoon run lands before his usual evening calls, so the reach notes are fresh when he picks up the phone.
- **Report:** none on a clean run. A one-line message only if a step is refused or fails.
- **Why it needs approval:** a routine runs without Drayden present and uses his plan. Iris does not create routines on her own.

## 6. Tests

- **File:** jobs/continuity/tests/test_continuity.py (plain unittest). Run with: `python3 /workspace/opentrain/jobs/continuity/tests/test_continuity.py -v`
- **Coverage:** the close flag (set from the "# Ended" line, rendered line and cap, refusals); the write guard (core, transcripts, SUMMARIES, standing goals, present shape, over-cap); the topics index (build, find, manual entries kept); memory weighting (gradient, high and mid override, monotonic recall cost, 90-day half-life, bump, caps); the between-calls run (writes only its own files, protected-file hashes unchanged, staleness detected); HOT_START (flag placed between core identity and PATHS, CONTINUITY section present, refusal above 16 KB leaves the old file); and `archive_call.py summary` setting the flag. Every test runs in a temporary tree.
- **Result, November 17, 2026:** 10 of 10 passed. The existing suites were rerun: test_core_gate, test_interruption_pass, test_pinned_layer, test_self_heal_log and test_stall_rule passed. test_call_tools shows two failures that are unrelated to this build. They test call_handoff.py, which was retired from the end-of-call path on November 15, 2026.
