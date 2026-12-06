# recall + weight audit (built 2026-12-05, Drayden's go on call 88d947f4)

or the typed chat, and the 1:53 AM request carried weight 0.

Files
- `recall.py` (new): `python3 jobs/continuity/recall.py <words> [-n 6] [--json] [--only warm,linked,memory,plain] [--skip plain] [--no-log]`.
  Methods: warm (read-only, torn last line skipped, weight = modest boost <= 0.25, never overrides relevance), linked (URLs, @handles,
  plain (rg, rare words weigh more). Every hit shows each method that found it. Log: `recall_state/recall_log.jsonl`.
  searchable) and chat_archive/stretches/*.jsonl; `AREA_PRIOR` 0.75 for those areas. Roll back: `index_research` / `index_chat_archive` = false in
  config/memory_search.json, or restore the backup.
- `weight_audit.py` (new): report [--snapshot] | rules | explain <n>|--text | dispute <n>|--rule <kind> --note ... | disputes. Read-only on
  warm thread, importance.py, memory_weights.json. Disputes (`recall_state/weight_disputes.jsonl`) are logged, never applied.
- Existing bound: weighted_bridge.py caps the demon's total bump at +0.05 per entry and importance at 1.0; `report` verifies both.
- importance.py: NOT changed. Recall finds lines by words; it does not need weight. A tested candidate (imperative-verb open_ask: read/watch/
  review/run/post...) raised Drayden-side weighted share from 63.5% to 71.6% (+45 lines), crossing the 70% warn bound, so it is not recommended.

Known gaps: PDFs are not indexed (e.g. ai-memory/notes/*.pdf); a single rare name that appears only in a PDF or only in a non-text file will not be found.
Linking on a weak query can pull in unrelated URL neighbours (labelled "via <term>").
Checks: `tests/recall_checks/test_recall.py`, `regress.py` (scratch copy paths under /workspace/recall-build).
