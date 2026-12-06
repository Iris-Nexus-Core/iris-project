# ADR-0007: Rebuild the epicenter at each chain commit; carry bounded recent_raw

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** CHANGELOG 2026-12-05, about 3:05 AM MST

## Context
The epicenter was fed only by the epicenter daemon, which had been stopped since 2026-11-29, so it froze; the chat and API commit paths never touched it.

## Decision
`core/epicenter_closeout.build_for_packet` rebuilds the epicenter from the live capture plus the exchange being committed, inside the commit write lock. A failure is logged and never blocks the commit. The packet gains a bounded `recent_raw` block (6,000 bytes).

## Consequences
The epicenter stays current without the daemon; packet size grew from about 7.2 KB to about 13.5 KB.
