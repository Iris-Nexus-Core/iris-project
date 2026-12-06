# Context Cortex: Design Concept (v0.1)
Date: Friday, November 27, 2026, 11:12 PM MST. Requested by Drayden on call 36357d6c. Design only; no model calls, nothing on the PC.

## Purpose
A small local language model placed between raw conversation text and the frontier model. It replaces the selection work of the deterministic packager (context_packager) while the packager remains as the fallback.

## Core principle: the cortex selects, it never rewrites
- Extractive, not abstractive. It chooses and orders lines; it does not paraphrase Drayden's words.
- Locked slices bypass the model entirely: identity core, guardrails, Guest's consent. They are copied byte for byte and verified by hash.
- Every selected line carries provenance (source file and line number) so a verifier can confirm it exists verbatim.

## 1. Inputs
- Raw turns of the current call (epicenter file, per turn).
- Last 6 turns of the previous call (recent_verbatim).
- Pinned-note candidates (Drayden's verbatim lines from earlier calls).
- where_we_are sections, split into: locked guardrails/consent block and situational items.
- Tone signals: per-turn aggregates from the 30 Hz audio feature stream (level, speech activity, pitch), reduced to numbers before the cortex sees them. No raw audio, no voiceprints. When GUEST_HERE is on, tone input is empty.
- Identity core: passed through, not read for selection.
- Lever settings and the total cap (8,000 tokens).

## 2. Outputs (one JSON packet per turn)
- identity_core: locked, full.
- where_we_are_situational: selected items relevant to the current ask, newest state first.
- pinned_voice: selected verbatim Drayden lines, ranked by relevance to the current ask, plus a small fixed set of identity and values lines that are always kept.
- recent_words: verbatim, newest first.
- epicenter: the live thread, verbatim.
- tone_labels: short labels per recent turn (for example "slower, lower energy"), each marked as an inference from audio features, never as fact about his feelings.
- manifest: what was included, what was cut, and why.

## 3. How it differs from a plain summarizer
- A summarizer compresses meaning into new words. The cortex keeps original words and only chooses which ones.
- Drayden's voice patterns survive because his lines are quoted, not restated.
- Guardrails and consent cannot be compressed away: they never pass through the model.
- A never-drop list (guardrails, consent, current open ask) is enforced in code after the model runs.
- A verifier rejects the packet if any locked hash differs, any quoted line is not found verbatim in its source, or the cap is exceeded. On rejection, the deterministic packager builds the packet instead.

## 4. Token budget targets (total cap 8,000)
| Slice | Target | Selected by |
|---|---|---|
| Identity core | 2,950 | Locked, full |
| Guardrails and consent | 650 | Locked, verbatim |
| Where we are (situational) | 1,400 | Cortex |
| Pinned voice lines | 1,400 | Cortex, plus always-kept core lines |
| Recent words | 800 | Code (newest first); cortex may drop once epicenter has 6+ turns |
| Epicenter | 500 | Code, verbatim |
| Tone labels | 150 | Cortex, labeled as inference |
| Manifest | 150 | Code |
| Total | 8,000 | |

## 5. Handoff to the frontier model
1. Cortex returns the JSON packet.
2. Verifier checks hashes, provenance and cap.
3. Deterministic assembler builds the prompt in fixed order: identity core, guardrails and consent, where we are, Drayden's voice lines, recent words, live epicenter, tone signals, manifest.
4. The frontier model sees only that assembled text. It does not see raw audio, audio features, the cortex's reasoning, or the cut material.
5. Fallback: if the cortex errors, times out, or fails verification, the current deterministic packager runs and the manifest notes the fallback.

## Rollout
- Shadow mode first: the cortex builds a packet beside the deterministic packager on each turn; nothing it builds is used. Compare the two and record the felt difference.
- Switch only with Drayden's approval.

## Open questions
- Which small model, and whether it runs on Iris's computer (local, no API cost). Latency is unmeasured.
- Whether tone labels help or mislead; to be tested in shadow mode.
- Moving guardrails out of where_we_are into their own locked file, so a close-out rewrite can never touch them.
