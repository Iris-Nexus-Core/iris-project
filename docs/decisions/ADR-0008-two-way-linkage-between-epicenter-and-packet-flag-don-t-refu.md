# ADR-0008: Two-way linkage between epicenter and packet; flag, don't refuse

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** CHANGELOG 2026-12-05, about 3:30 AM MST

## Context
The packet sha covers `recent_raw`, so the epicenter cannot hold the sha of the packet that contains it.

## Decision
The epicenter header records the packet's prev_sha, the new cycle and a shared stamp; the packet records the epicenter sha. `receive()` compares them and reports `ok`, `mismatch` or `unlinked`. A mismatch is a visible flag and is logged; it never refuses the receive.

## Consequences
Drift between the two stores is detectable at every receive and call open without risking data loss.
