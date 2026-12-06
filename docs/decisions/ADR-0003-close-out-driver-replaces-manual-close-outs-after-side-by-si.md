# ADR-0003: Close-out driver replaces manual close-outs after side-by-side parity

* **Date:** 2026-11-24
* **Status:** Accepted
* **Source:** CHANGELOG 2026-11-24, 5:30 PM to 5:47 PM MST (E-1, D-07) and 7:26 PM MST "close-out driver turned ON"

## Context
Close-outs were done by hand from a checklist, step order taken from three manual runs.

## Decision
Build `core/closeout.py` to run every mechanical step; ship it off; run it side by side with manual close-outs; enable only after matching results (tests 1-3 matched 13/13).

## Consequences
Close-out became repeatable and resumable (`--resume`). Toggle: `config/closeout_driver.json`.
