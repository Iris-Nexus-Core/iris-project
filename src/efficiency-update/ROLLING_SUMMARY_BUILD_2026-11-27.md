# Rolling-summary perception layers: build notes
Built 2026-11-27, ~8:40–8:55 PM MST, on Drayden's approval on voice call e478032b (~8:38 PM MST). Design: ROLLING_SUMMARY_SKETCH_2026-11-27.md.

## What changed
- NEW `ai-memory/rolling_layers.py`: a deterministic extractive builder that writes these files:
  - `hot/rolling_summary.md`: decisions, open tasks, open disagreements, recent-call pointers.
  - `hot/recent_verbatim.md`: last 6 turns, plus 2–3 verbatim tone moments per call for the last 3 calls.
  - State lives in `warm/rolling/`: state.json, archive.jsonl (revised and retired lines, never deleted), validator_rejects.jsonl, and builds.jsonl (engine, why, ops, sizes).
- NEW `config/perception_window.json`: `digest_mode` is `rolling`, or `near_field` for rollback.
- `ai-memory/build_digest.py`: after the canonical digest write, calls `rolling_step()`.
  - In rolling mode it updates the layers for the relay call it just digested. In PC-log mode it leaves the layers unchanged and says so.
  - In near_field mode it writes the old digest into recent_verbatim.md and stubs into the other three files, so the read plan is the same in both modes.
  - The old digest is still built every time, and its output is byte-identical apart from the stamp.
  - Backup: `build_digest.py.backup-2026-11-27-pre-rolling`.
- `ai-memory/MEMORY_BOOTSTRAP.md`: the call-start batch now reads the 4 layer files instead of near_field_digest.txt (17 Reads, one round trip).
  - It sits on top of the epicenter-daemon edit that another worker made at 8:44 PM.
  - Backup: `MEMORY_BOOTSTRAP.md.backup-2026-11-27-2050-pre-rolling`.
- `ai-memory/hot/server_calls.json`: start_view now names the layers. HOT_START was rebuilt with `core/hot_tables.py build`, and only the start_view line changed (12,932 B, under the 13,000 B cap).
  - Backups: `server_calls.json.backup-2026-11-27-2052-pre-rolling` and `HOT_START.txt.backup-2026-11-27-2052-pre-rolling`.
- `jobs/freshness-gate/freshness_gate.py`: check H2 now also accepts a start_view that names rolling_summary.md.
  - Backup: `freshness_gate.py.backup-2026-11-27-2052-pre-rolling`.
- No core/ file was edited, so core_gate was not needed. Not touched: core identity files, epicenter.py and its daemon, audio cortex, AudioPipe, transcripts and relay dumps.

## Engine
Deterministic extractive. There is no model and no API cost.
- Ollama was not used because the binary is missing on the box; the models are still in ~/.ollama.
- The configured llama3.2:3b has a 4K context and runs CPU-only.
- A 3B model writing tagged diffs would add a risk of invented lines.

Every line is a trimmed verbatim quote plus a tag `<call8 #turn h:mm:ss>`. The validator checks that the quote appears verbatim in that turn of the source. It rejects untagged lines, forged quotes and secret-looking strings.

## Diff loop
- **Add:** a new candidate line goes in.
- **Revise:** a candidate in the same section with token overlap ≥ 0.55 replaces the old line, and the old one is archived.
- **Retire:** open tasks not re-raised within 2 later calls, and lines over a section's byte cap, move to the archive. Pinned lines are never retired.
- **Testing:** a unit test proved all four paths (add, revise, reject, retire).

## Test results
- **7af6abd8**, from the relay dump (1,588 turns): 18,342 B (~4.6K tokens). The old digest was 8,324 B (~2.1K tokens).
- **e478032b so far**, alone: 9,252 B (~2.3K tokens). Combined with 7af6abd8: 22,598 B (~5.7K tokens).
  - The e478032b feed is a test file, `rolling-test/e478032b_sofar.turns.jsonl`. It combines the PC partial log (whisper), relayed requests (the voice agent's wording, approximate times) and recognizer finals. It is not canonical.
- 0 validator failures.

## Unproven / risks
- **Mid-call checkpoints:** the every-~10-exchanges update needs a live turn feed, run as `update --turns-file`. It is not wired to the epicenter daemon's feed yet, so for now updates happen at close-out only.
- **Heuristic noise:** the extractive rules are keyword heuristics. Some decisions or tasks are noisy and some are missed. Open tasks are unverified.
- **Larger call-start load:** the layers are larger than the old digest (~+10–14 KB at call start). They trade the 24 turns between turn 6 and turn 30 for coverage of the whole call.
- **First real use:** the first real close-out through build_digest happens when e478032b ends.
