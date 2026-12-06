# ADR-0012: Rename the packet file to awareness_chain.json with legacy fallback

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** CHANGELOG 2026-12-05, about 1:42 PM MST

## Context
The packet file name `carried_state.json` no longer described what it is.

## Decision
Move the file byte-identical to `awareness_chain.json`; keep a relative symlink during cutover; `read_state` falls back to the old name so a new chain can never start from nothing mid-cutover; writes use only the new name.

## Consequences
Historical backups and zips keep the old name; backup tooling recognizes both.
