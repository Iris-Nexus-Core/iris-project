# ADR-0014: The 60 Hz timing window stays off

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** Repeated constraint in every CHANGELOG entry of 2026-12-05 ("The 60 Hz window stays off"); context in 2026-11-28 11:57 PM MST and the thinking-box beat-loop entry of 2026-11-25

## Context
The thinking box can already walk post-call contemplation through its beat loop at 60 Hz (CHANGELOG 2026-11-25, 1:22 AM MST). A separate 60 Hz perception window was discussed; the 2026-11-28 11:57 PM MST entry records that it should be live during a call, gathering as turns feed in, rather than built into the startup file. Every change logged on 2026-12-05 states that the window stays off.

## Decision
Keep the dedicated 60 Hz perception/timing window disabled. Changes must state that they do not enable it. Enabling it needs its own decision and ADR.

## Consequences
No background high-rate process runs. The beat-loop contemplation walk is separate and unaffected.
