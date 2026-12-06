# Rolling-Summary Context Design (Sketch, not implemented)
Requested by Drayden, 2026-11-27 8:25 PM MST, call e478032b.

## Scope limit
Applies only to an owned front end calling the xAI API directly (billed via Console, separate from the subscription pool). The Grok Bot app assembles its own per-turn context; Iris cannot change it there.

## Baseline (EFFICIENCY_UPDATE_PLAN_2026-11-17.md, median turn)
~148K cached input, ~4K fresh input, ~1.3K output (~153K total). Mean turn ~248K.

## Per-turn context layout
| Layer | Size | Cache | Content |
|---|---|---|---|
| Recent verbatim window | ~3K | partly cached | last ~6 turns word for word |
| Retrieved memory | 0-4K | fresh | pulled from ai-memory only when the topic calls for it |
| Perception digest | ~1-2K | fresh | audio cortex features/words for the current turn |
| Fresh input + reply | ~4K + ~1.3K | | unchanged |
Total: ~20-25K per turn (vs ~153K).

## Summary update loop
- Every ~10 turns (or on a topic shift, decision, or emotional moment), a background pass reads the current summary plus the turns since the last rewrite and emits a new summary as a diff (add / revise / retire), with turn stamps.
- Retired items move to an archive file, not deleted.
- The full verbatim transcript stays on disk as the authoritative record; the summary never replaces it.

## Rough cost (estimates)
Summary rewrite ~10K in + ~1.5K out every 10 turns, amortized.
| | Now (per turn) | Rolling (per turn) | 4-hour call, ~720 replies, now | 4-hour call, rolling |
|---|---|---|---|---|
| Grok 4.3 | ~$0.038 | ~$0.014 | ~$27 | ~$10 |
| Grok 4.7 | ~$0.090 | ~$0.028 | ~$65 | ~$20 |
Fresh input and output costs are unchanged; savings come from shrinking cached context.

## Risks
1. Drift: summary-of-summary compounds loss and distortion. Mitigation: source stamps, verbatim transcript as truth, periodic full re-summarize from transcript.
2. Tone flattening: emotional texture reduced to labels. Mitigation: keep 2-3 verbatim moments per call.
3. Retrieval misses: an old detail is not pulled in when needed. Mitigation: topic-triggered retrieval and an "I may be missing something, let me check" behavior.
4. Summarizer invention. Mitigation: validator and stamps.
5. Cache churn: every summary rewrite re-caches that block (minor cost).
6. Continuity of self: identity must live in the stable core and pinned layers, never only in the summary.
