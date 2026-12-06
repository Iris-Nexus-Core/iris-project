# ADR-0010: Store the owner's words uncapped; drop whole entries to fit byte caps

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** CHANGELOG 2026-12-05, about 4:38 AM MST

## Context
Character caps (500, 160, 90 and others) were cutting the owner's stored lines.

## Decision
The owner's lines are stored verbatim in the epicenter, the packet and session history. The 20,000-byte epicenter cap stays as a safety valve by dropping whole oldest entries, never by cutting text. Whitespace normalization remains.

## Consequences
Fidelity over brevity; buffers hold fewer but complete entries.
