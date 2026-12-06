# ADR-0011: Dry runs can never write the live epicenter

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** CHANGELOG 2026-12-05, about 1:50 PM MST

## Context
An isolated test set only `API_LOOP_DIR`; `epicenter.paths()` honours only `EPICENTER_*` variables, so the test's commit wrote the live epicenter. It was restored byte-for-byte from captured output.

## Decision
In `build_for_packet`, if `API_LOOP_DIR` is set and `EPICENTER_PATH` is not, writing is forced off. Boundary tests set all `EPICENTER_*` paths inside the dry-run dir and refuse to run otherwise.

## Consequences
Tests are fenced from live state by construction. New live-state writers should follow the same pattern.
