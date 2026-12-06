# ADR-0015: Pre-merge parity check practice

* **Date:** 2026-11-24
* **Status:** Accepted
* **Source:** CHANGELOG 2026-11-24, 6:23 PM to 6:26 PM MST

## Context
Merging branches into the base agent had no general checklist.

## Decision
Adopt `src/base-agent/parity-check/` (procedure, gap-table template, merge-path checklist): audit, decide each gap, then integrate; nothing changes automatically.

## Consequences
Merges are deliberate and reviewable.
