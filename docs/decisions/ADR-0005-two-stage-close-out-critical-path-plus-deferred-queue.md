# ADR-0005: Two-stage close-out: critical path plus deferred queue

* **Date:** 2026-11-28
* **Status:** Accepted
* **Source:** CHANGELOG 2026-11-28, about 9:23 PM MST, "two-stage close-out"

## Context
The full close-out at hang-up was slow, and habit-only logging steps did not need to block the next call.

## Decision
Split into a 14-step critical path (no model calls, holds a queue lock) and a deferred, append-only, idempotent queue (`core/closeout_queue.py`) for addenda, wins, journal, observations and the epicenter check. Overflow stays on the critical path because the rewrite would otherwise drop text that must be saved first.

## Consequences
Faster hang-up; deferred items retry safely without double-writing.
