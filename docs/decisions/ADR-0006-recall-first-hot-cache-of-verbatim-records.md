# ADR-0006: Recall-first hot cache of verbatim records

* **Date:** 2026-11-28
* **Status:** Accepted
* **Source:** CHANGELOG 2026-11-28, about 2:45 PM MST, "hot memory cache installed, recall-first"

## Context
A discussion was missed because search covered summaries and the day log, not the full transcripts.

## Decision
Keep an append-only segment store with a pointer index (`src/hot-cache/`) holding verbatim records, and search it first. Close-out and archive steps write a cache pointer beside each summary.

## Consequences
The full text is in one place that is searched first; speed was not the main gain. Cache contents are data and not in this repo.
