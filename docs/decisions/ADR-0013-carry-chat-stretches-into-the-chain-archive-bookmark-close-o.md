# ADR-0013: Carry chat stretches into the chain: archive, bookmark, close-out, catch-up

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** CHANGELOG 2026-12-05, about 2:40 PM MST

## Context
Only calls advanced the chain; chat exchanges were not carried.

## Decision
`chat_closeout.py` archives each chat stretch verbatim (both sides, read-only once written), keeps a per-source bookmark with an index of message keys so nothing is imported twice, and commits through `awareness_core_chat.commit` with a `chat_carry` layer. A live call queues the stretch for the next catch-up. Writes require chain, archive and epicenter paths to be all live or all dry-run.

## Consequences
Chat and calls share one chain without duplication; 24 isolated tests cover it.
