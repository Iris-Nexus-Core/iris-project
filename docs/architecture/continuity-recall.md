# Continuity and recall

**Code:** `src/continuity/, src/hot-cache/, src/freshness-gate/, src/rolling-follower/, src/memory-provenance/`

* `continuity/memory_search.py` - two-pass conversation search with split-vocabulary fallback (2026-11-28); alias groups are site data (generalized in this export).
* `continuity/recall.py` - layered recall: warm thread, then linked records, then memory, then plain search.
* `continuity/memory_weight.py`, `weight_audit.py`, `topics_index.py`, `between_calls.py`, `close_flag.py`, `hot_section.py`.
* `hot-cache/` - append-only segment store of verbatim records with a pointer index, searched first (recall-first, ADR-0006). `hc` is the CLI wrapper; `RECALL_FIRST.md` is the procedure.
* `freshness-gate/` - read-only check that start-of-call files are current; relay close-out helpers.
* `rolling-follower/` - keeps rolling-summary layers fresh mid-call every ~10 items, no model.
* `memory-provenance/` - provenance design and demo.

See also: [overview](overview.md), [decisions](../decisions/README.md).
