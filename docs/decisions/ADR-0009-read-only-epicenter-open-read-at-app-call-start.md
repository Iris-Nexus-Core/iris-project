# ADR-0009: Read-only epicenter open-read at app call start

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** CHANGELOG 2026-12-05, about 3:54 AM MST; extended 4:53 AM MST "Full-context open load"

## Context
No call-start read into context existed for app calls; `epicenter.py open` writes a live buffer and is the wrong command.

## Decision
`core/epicenter_open.py` prints cycle, chain, linkage, the epicenter, the packet (display copy) and a 40,000-byte verbatim raw window; it writes nothing except one `open-read` log line. The hook is the first relayed turn of a call. `epicenter.py open` is not used.

## Consequences
Calls open with full recent context and no side effects; output is about 67 KB and may need paging.
