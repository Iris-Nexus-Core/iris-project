# Context Cortex: Local After-Processor Redesign (v0.4, 12-ID cap)
Date: Saturday, November 28, 2026. v0.1 written about 10:55 AM MST. v0.2 revised about 2:30 PM MST (Qwen-first phase 1). **v0.3 revised about 3:02 PM MST** to add the two-lane design Drayden agreed at 2:46 PM MST (chat t3097u/t3098u). **v0.4 revised about 3:13 PM MST:** Iris, under authority Drayden delegated at 3:07 PM MST, applied the 12-ID cap with a required reason code per pick, and a required recent-turn ID when recent turns exist (shadow/after-processor only). Prior versions: `design/context_cortex_after_processor_2026-11-28.md.backup-20261128-1426-pre-qwen-phase1` (v0.1) and `design/context_cortex_after_processor_2026-11-28.md.backup-20261128-1500-pre-two-lanes` (v0.2). v0.3 is kept at `design/context_cortex_after_processor_2026-11-28.md.backup-20261128-1508-pre-12id`. Written by Iris on her own computer (the box). This v0.4 revision applies the 12-ID cap to the shadow cortex (prompt, schema, config, verifier) and updates this document; no replay, no rescore, no live-flag change, nothing touched Drayden's PC, no external LLM API. The deterministic packet builder was not edited.

This document supersedes the *live-path* recommendation in `design/context_cortex_options_2026-11-27.md` (Friday, November 27, about 11:40 PM MST) and the selector-on-the-turn design in `design/context_cortex.md`. The earlier non-negotiables stand: locked identity slices are never sent to a model, the verifier and deterministic fallback remain, and nothing the cortex builds is used live until Drayden reviews the shadow logs and approves a switch.

## 0. Short answer (recommended strategy)
The cortex has two lanes, agreed by Drayden at 2:46 PM MST (section 11). The **fast lane** runs in-call, every turn, with no model: key words from his turn (best from the raw PC capture, because the call relay paraphrases) are searched in the hot cache, and the top few matching raw lines, with call id and MST time, go into Iris's view before she answers. His goal, in his words, is to help Iris's perception get back into the conversation with him quicker. The **slow lane** is the Qwen 4B after-processor, post-call or in quiet gaps, which weighs which past moments matter and leaves richer notes the fast lane can find next time. The hot cache (`/workspace/iris/hot_cache`) is the raw layer underneath both.

The existing deterministic packager remains the only builder of the package that goes to the frontier model, so a live turn stays in the millisecond range it already occupies. Neither lane is built or wired into a live package in this revision.

**Phase 1 is Qwen3-4B-Instruct-2507 only (Q4_K_M, already downloaded).** There is no embeddings-only phase and no duplicate build. This is Drayden's decision of Saturday, November 28, 2026, about 11:45 AM MST (section 1). The shadow hook builds the **normal** package and the **enriched** package side by side and logs both; **only the normal package goes to the frontier model**. Both live flags stay off.

**Current phase: local only, no API, for isolation.** This is Drayden's decision for this cortex build phase, not a standing or permanent rule; he has called an API the honest future path. The enrichment store is written so an optional API backend can be added later if he chooses, with outputs labeled by provenance.

The embeddings-only baseline (nomic-embed-text ranking) is not built. It is the fallback his reasoning names: if Qwen proves wrong, run the embeddings baseline then and compare. Qwen2.5-1.5B remains only a memory fallback if the 4B cannot be loaded safely in an idle window. The 12-ID cap with a required reason code, and a required recent-turn ID when recent turns exist, was applied at 3:07 PM MST by Iris under authority Drayden delegated (sections 5 and 10). The finished 20-turn baseline remains the clean 25-ID comparison; no replay was run when the cap was applied. Locked identity slices are never sent to a model, the verifier and deterministic fallback stay, and nothing is used live until Drayden reviews the shadow logs.

## 1. Decisions directed and validated
On Saturday, November 28, 2026, at about 10:50 AM MST, Drayden directed and validated the following, after reviewing the shadow-run speed:

1. **The generative cortex is too slow for live turns.** Measured end-to-end latency on local Qwen3-4B-Instruct-2507 Q4_K_M, nice 19, ionice idle, 2 of 8 threads, was **52.1 s to 322.0 s per replay turn** (section 4). Live packages continue to come from the existing fast deterministic packager.
2. **The cortex is redesigned as a local after-processor.** It enriches tables, summaries, and packet pools after a call or in quiet gaps. It does not run in the live turn loop.
3. **Current phase: local only, no API, for isolation.** He wants this process isolated from the frontier model so we can tell Iris's own selections from the frontier model's. At about 10:51 AM MST he clarified that this no-API choice is **for this cortex build phase only, not a standing or permanent rule**, and that he may change it later.
4. **He trusts Iris to choose the strategy** inside those bounds. Nothing goes live until he reviews the shadow logs and approves a switch (a rule in force since the Nov 27 build, call 36357d6c).

**Phase 1 starts with Qwen; the embeddings-only baseline is skipped (11:43-11:50 AM MST, call 8f602fd3).** At 11:42 AM MST my own wording was that phase 1's after-processor was embeddings only, ranking by meaning, with Qwen only in the replay test. Drayden questioned the value of that baseline: at 11:44:20 AM he said, "it adds more complexity to build and test and token time." He asked for my intuition at 11:44:53 AM ("Do you think the twin model post-processing is going to give us richer detail than just using the standard lookup tables?"); at 11:45:08 AM I said yes. He then decided at **11:45:12 AM MST**, quoting him:

> "I just want to start with the thing that I assume is going to be the more powerful thing. The risk is is that one of these times we get bitten by something that our assumption was wrong and, and we may have to, uh, restructure something in the future. But, but the benefit is that you can iterate faster and we can iterate faster without having to burn so many tokens doing it."

At **11:45:53 AM MST** I said: "Starting phase one with Qwen in the after-processor. ...I'll update the design doc to match." That update was not made then; it is made in this revision (v0.2, about 2:30 PM MST, directed in the approved job of 2:24 PM MST, call ed23df2e). At 11:48:27 AM he described the fallback: "The worst thing that could happen is we'd be completely wrong about using a language model instead of lookup tables. And, and all that would mean is to go back and do the baseline test and compare it to verify that we were wrong about that and the lookup tables are in fact better. And then you'd move forward." At 11:49:14 AM he added that the fallback "doesn't even really increase the cost more than what it would, than, than what we had already saved," because it is work not yet done. I had said at 11:46:46 AM that the baseline data would have been cheap insurance; at 11:47:21 AM I agreed it is a second design, a second build and parallel test runs, which is real overhead. His rule going forward: intuition first, data second, and if it bites, restructure; and a lighter alternative should be offered when he asks for one (11:50 AM).

Live flags as of the v0.2 revision, in `context_cortex/cortex_config.json`: `shadow_enabled_live` false, `use_for_live_packets` false. Neither was changed.

## 2. What it produces, and how live code consumes it cheaply
The after-processor writes a versioned enrichment store on the box (JSON files beside the existing memory snapshots are enough for phase 1; a table can come later). Qwen3-4B-Instruct-2507 is the only after-processor in phase 1; there is no embeddings stage. It does not rewrite `IDENTITY_CORE`, `GUARDRAILS.md`, `where_we_are.md`, pinned lines, or the live packager's default behavior.

### 2a. Store contents
| Object | What it holds | Who writes it |
|---|---|---|
| Pre-ranked ID pools | Ranked IDs for `where_we_are` (W), pinned (P) and recent (R), each with the model's order position and the model id and date (Qwen3-4B-Instruct-2507 Q4_K_M, gguf sha256 recorded in the manifest) | Phase 1: Qwen. The 20-turn baseline used a 25-ID `order`. As of 3:07 PM MST the shadow schema caps `order` at 12 IDs (sections 5 and 10). |
| Per-topic relevance tables | Topic key (a short closed label from the close-out, e.g. an open ask or a recurring thread) → ranked IDs | Phase 1: Qwen, run per topic after the call. A topic with no valid output is left out, not filled by another ranker. |
| Line reason codes | Required per-ID code from a closed enum (`matches_open_ask`, `recent_decision`, `standing_preference`, `topic_support`, `continuity_from_last_call`, `low_relevance`). No free text. Code may also assign `required_recent` when inserting a recent-turn ID the model omitted. | Applied 3:07 PM MST (sections 5 and 10). The 20-turn baseline predates this and does not include reasons. Picks without a valid reason fall back. |
| Tone and importance tags | Closed-vocabulary tags (importance: `high` / `normal` / `background`; tone labels as already designed), each marked an inference, never a fact about his feelings | Tone is the cortex `tone` field Qwen already returns (logged in the baseline); importance may be a function of rank (est.). Tone stays empty while `GUEST_HERE` is on. |
| Manifest | Schema version, call id, `produced_at`, source sha256 for each snapshot used, model hash, provenance (`local_llm`, or later `api` if he adds that path), and a freshness window | Code, always. |

Drayden's lines stay verbatim. The store holds IDs, scores, codes and tags, not paraphrases. If the cortex emits a compression, it may cover at most three non-Drayden lines, at most 180 characters each, and must pass the existing lexical check (numbers, names, negations). A failed check is replaced by the verbatim line, as today's cortex already does.

### 2b. Live consumption (milliseconds, no model)
On each live turn the deterministic packager:

1. Inserts the locked identity core and `GUARDRAILS.md` from disk, as it does today. These never come from the store.
2. Inserts the never-drop list (current open ask, live epicenter, newest recent turns) by the existing rules.
3. If an enrichment store is present, it checks: schema version, provenance allowed for this phase, source sha256 still matches the current snapshots, and the store is inside its freshness window. Any failure: ignore the store and build exactly as today. Log the reason.
4. If the store is valid, fill each remaining slice budget by walking the pre-ranked IDs (the topic table whose key best matches the current ask, if one does; otherwise the general pool), skipping unknown, locked, or already-included IDs. Code, not a model, stops at the slice budgets and the 8,000 cap (pinned 2,300, where_we_are 1,400, recent 1,000, epicenter 600, from `cortex_config.json`).
5. Attach any reason codes and tags to the tone and manifest slices, labeled as inference.
6. Run the existing verifier on the assembled packet (section 6). On rejection, rebuild with the unenriched deterministic path and record a fallback.

A topic match is a cheap lexical comparison of the current ask against the topic keys already in the store, not a model call. If no key matches, use the general pool; never run a model mid-turn.

The frontier model still sees only the assembled packet, at most 8,000 tokens, in the same slot order as today. It does not see raw audio, the after-processor's prompt, or cut material.

## 3. When it runs
The after-processor runs only when all of the following are true, checked immediately before start and polled while it runs:

- `call_live` is false, and `CALL_OPEN` is not set.
- `active_red` and `supervisor_red` are false, and `AUDIO_RED_STOPPED` is not present.
- Status in `/workspace/iris/alerts/status.json` is readable and fresh (the replay path already treats a stale or unreadable status as unsafe; the after-processor must do the same).
- `GUEST_HERE` is off (see below).
- Memory and load headroom meet the budget in section 8, measured at start, not assumed.

**Post-call close-out** is the primary window: after the call is closed, run once over that call's snapshots and the standing pools. **Idle windows** are secondary: a quiet gap long enough to finish a bounded job (a Qwen batch) without crossing a live turn.


**`GUEST_HERE` behavior (recommendation, not yet directed).** While `GUEST_HERE` is on, do not start or continue the after-processor at all. Live packets come only from the deterministic packager, and tone tags are empty. This is stricter than the November 27 draft, which left open the choice between skipping the cortex and only blanking the tone input. I recommend the skip, because the after-processor must not run in a situation that flag is meant to pause. This remains a decision only Drayden can make (section 10).

## 4. Model choice (measured numbers first; estimates labeled)
All generative figures below are from the shadow replay of Qwen3-4B-Instruct-2507 Q4_K_M on this box, llama.cpp b12823, port 18931, `cache_prompt` on, temperature 0, 2 threads, ctx 8,192, `max_output_tokens` 300, nice 19, ionice idle, virtual-memory cap 12,000,000 KiB. Server RSS was about 6.0 GiB at load (includes the memory-mapped model). No new model was run for this document.

The 20-turn replay is **incomplete**. Nine cortex packets were built (plus one fallback when the audio guard killed the server during the first run). The second run crashed after `488d4e67#0` when replay logging called `json.loads` on truncated model output (300-token cap). Eleven turns of call `488d4e67` were not run (`#3` through `#40`). The box later restarted at about 00:40 AM MST; this turn leaves the replay paused, as directed.

### 4a. Measured generative latency (Qwen3-4B Q4_K_M)

| Measurement | Value | Notes |
|---|---|---|
| 60-second llama-bench, 2 threads, during a live call (Nov 27) | **74.8 tok/s prompt, 5.62 tok/s generation** | Same night, same binary. |
| Qwen2.5-1.5B llama-bench, same conditions | **202.2 tok/s prompt, 13.72 tok/s generation** | Already on disk. About 2.4× the 4B bench generation rate. Quality of this 1.5B on the cortex task is **not measured**. |
| Cold, real turn `71ad9f5e#0` (Nov 27, 11:58 PM MST, call live, load average about 5.6) | 4,839 prompt tokens at 43.9 tok/s, 173 output tokens at 2.41 tok/s, **181.7 s end to end** | cache_n = 0. Slower than the bench because live speech jobs were on the cores. |
| Cold, real turn `71ad9f5e#5` (Nov 28, 12:16 AM MST, no call live) | 4,862 prompt tokens at 44.6 tok/s, 164 output tokens at 2.46 tok/s, **175.4 s end to end** | cache_n = 0. |
| Warm-cache turns (cache_n 4,081 to 5,042) | **52.1, 81.4, 97.8, 104.9, and 224.6 s** end to end | Generation stayed about **1.9 to 2.5 tok/s**. The 52.1 s turn (`71ad9f5e#17`) emitted only 62 tokens (7 IDs). The 224.6 s turn (`7d6e45f6#9`) recorded 137.3 s of model eval time (928 new prompt tokens at 17.9 tok/s, 166 output at 1.93 tok/s); the extra wall-clock time is in the log and is unexplained, not invented. |
| Partial-cache turns after a snapshot change | **130.0 s** (`7d6e45f6#2`, cache_n 1,363) and **322.0 s** (`488d4e67#0`, cache_n 1,810) end to end | `488d4e67#0` model eval time was 169.4 s (3,720 prompt tokens at 29.0 tok/s, 79 output at 1.89 tok/s). Same note: end-to-end is longer than eval time, cause not determined. |
| Prompt-cache reuse | cache_n about 4,081 to 4,094 on same-call warm turns; also 4,953 and 5,042 | Prefix caching works. It does not bring a live turn under a useful budget, because generation alone is about a minute or more at 2 to 2.5 tok/s. |

These numbers are why the live-path design is rejected, and why a post-call generative pass is still feasible: a few minutes after a call is acceptable if the job can be killed instantly and never overlaps live audio.

### 4b. Recall and lock checks on the turns that were run
Labels were written before any packet was built (`needed_lines_labels.json`, 11:52 PM MST Nov 27; IDs remapped by exact text at 11:53 PM). The current file has **six** turns with needed-line groups (the November 27 write-up said seven; I am going by the file). Five of those six were scored; `488d4e67#40` was not reached.

| Turn | End-to-end latency | Recall, code / cortex | Consecutive share (longest run, picks) | Lock checks |
|---|---|---|---|---|
| 71ad9f5e#17 | 52.1 s | 0.5 / 0.5 | 0.17 (2, 7) | all six passed |
| 7d6e45f6#2 | 130.0 s | 1.0 / 0.5 | 0.22 (2, 10) | all six passed |
| 7d6e45f6#4 | 81.4 s | 0.0 / 0.5 | 0.78 (13, 24) | all six passed |
| 7d6e45f6#9 | 224.6 s | 1.0 / 1.0 | 0.50 (6, 25) | all six passed |
| 488d4e67#0 | 322.0 s | 0.5 / 1.0 | 0.00 (1, 10) | all six passed |

Mean recall on those five turns: code 0.60, cortex 0.70. Small sample, incomplete replay. Every completed cortex packet also passed identity sha256, guardrails sha256, guardrails bytes present, Guest's consent line byte for byte, Drayden's lines verbatim, and the cap. No compressions were proposed on these turns. Run 1, turn `71ad9f5e#5`, fell back when the audio guard killed the server (RED at 11:59:17 PM MST); that is the designed behavior. Run 2 logged no audio RED and no `call_live` event.

### 4c. Model choice: Qwen3-4B only in phase 1
| Option | What is measured | What is estimated | Role |
|---|---|---|---|
| **Qwen3-4B-Instruct-2507 Q4_K_M** (already downloaded, 2,497,281,120 bytes, unsloth, Apache 2.0) | Sections 4a-4b. IFEval 83.4 on the 2507 card (Nov 27 research). Strict-JSON pilot 8 of 12 on original Qwen3-4B Q4_K_M (Kingy AI; tiny sample, not our task). | Warm refresh of an enrichment request: about 1 to 4 minutes per request at 2 threads (the measured range supports this as an order of magnitude). | **The phase 1 after-processor.** Post-call and idle only. Chosen by Drayden, 11:45 AM MST Nov 28. |
| **Qwen2.5-1.5B** (already on the box, Apache 2.0) | Bench only: 202.2 / 13.72 tok/s (section 4a). No shadow packets were built with it. | Roughly 2x faster than the 4B (est., from the bench ratio). Instruction quality on this task is unknown; a related Qwen3 1.7B scored 3 of 12 on the same strict-JSON pilot (Kingy AI). Qwen2.5-**3B** is *not* Apache and stays out. | **Memory fallback only**, if a start-of-job check says the 4B cannot be loaded safely. Not a comparison arm. |
| **Embeddings-only ranking** (nomic-embed-text on the box; one `/api/embed` call at about 92 ms on Oct 20, 2026, a single data point) | One data point only. | Not built. | **Dropped from phase 1.** Held in reserve: if Qwen proves wrong (Drayden's words, 11:48 AM), run the embeddings baseline then and compare. |

The Nov 27 research found no Ollama binary installed; llama.cpp (build 12823) was installed later for the 4B shadow run and is what phase 1 uses. No new install and no new model download is part of phase 1.

*Note on the figures above.* Sections 4a-4b come from the earlier partial replay, which Drayden declared invalid at 11:19 AM MST (archived at `shadow_logs/archive_invalid_partial_2026-11-28-0051/`). They stay here as the speed evidence behind his decision that the cortex is too slow for live. The restarted baseline, still in progress at 2:25 PM MST, has so far recorded 68.3 to 241.3 s end to end on its ten cortex turns (same model, same low-priority settings; not yet a result).

## 5. Consecutive-ID filling, and the 12-ID cap (applied 3:07 PM MST)
When the 4B was allowed up to 25 IDs, it often padded with runs of adjacent IDs rather than judging each pick. The finished 20-turn baseline (2:50:28 PM MST, `design/context_cortex_baseline_results_2026-11-28.md`) measured a mean consecutive-ID share of **0.77** on 19 cortex turns; **15 of 19** returned the full 25 IDs; and three different asks on `488d4e67` (#28, #32, #40) produced the **identical** 25 picks. The model also dropped every recent-turn line on 9 of 19 cortex turns. One fallback (`488d4e67#6`) hit the 300-token output cap mid-JSON.

The figures immediately above are from that 20-turn baseline. The earlier partial-run shares listed in v0.1 of this section (0.54 to 0.79 on 25-pick turns) were from a run Drayden later declared invalid; they are not the basis of this decision.

**Applied, Saturday, November 28, 2026, 3:07 PM MST, by Iris under authority Drayden delegated.** The shadow/after-processor schema and prompt now cap `order` at **12 IDs** and require a **short reason code** from a closed enum for every pick (`matches_open_ask`, `recent_decision`, `standing_preference`, `topic_support`, `continuity_from_last_call`, `low_relevance`). The verifier rejects a pick with no valid reason and falls back to the deterministic packet. A smaller `order` also cuts output tokens, which should reduce truncation fallbacks like `#6`. If the pool has recent-turn lines and the model includes none, code inserts the newest R-ID (reason `required_recent`, flagged as inserted by code) so a packet cannot silently drop the last call. The 20-turn baseline remains the clean 25-ID comparison; this cap was not used in that run, and no replay or rescore was run when it was applied. Live flags stay off. The deterministic packager was not edited.

## 6. Locked slices and verifier
Principle, unchanged: **the after-processor proposes IDs and tags; code disposes. Locked material is never in a model's input or output, and is not copied into the store.**

| Non-negotiable | Mechanism | Check |
|---|---|---|
| Identity core | Read from disk by the live packager, inserted in slot 1. Not sent to the 4B. The pool builder already drops exact copies of identity-core lines (this catch was real: where_we_are snapshots repeated five working-preference lines; the prompt guard refused them). | sha256 of the inserted block equals sha256 of the on-disk identity core. Mismatch: ignore enrichment, fall back. |
| `GUARDRAILS.md` | Same, inserted in slot 2, never a candidate. | sha256 match, and the block appears in the assembled packet. |
| Guest's consent line (line 6 of `GUARDRAILS.md`, the line containing "Guest's speech-layer consent") | Part of the locked guardrails block. | Byte-for-byte presence. |
| Drayden's lines | Verbatim only. No compression of pinned lines, of speaker-Drayden lines, or of any line with a quoted span. | Verbatim check. |
| Unknown or stale IDs | Store IDs must exist in the current pool. Source sha256 on the store must match current snapshots. | Miss or hash mismatch: ignore the store. |
| Cap | Code enforces per-slice and 8,000 total. | Over cap: unenriched deterministic rebuild. |
| Fail closed | Malformed JSON, timeout, `GUEST_HERE` on, audio RED, `call_live`, stale status, or any check failing. | Deterministic packet, reason in the manifest. The Nov 27 audio-guard kill already demonstrated this path. |

Unit tests already on disk (13 of 13 passing as of the Nov 27–28 shadow report, no model involved) cover the locked-text and fallback cases. Phase 1 adds tests that a stale or hash-mismatched store is ignored, and that the live path makes no network or model call.

## 7. How to measure benefit
The shadow hook builds two packages for each turn and logs both:

- **Normal package:** today's deterministic packager, enrichment store closed. This is the only package that goes to the frontier model.
- **Enriched package:** the same packager with the Qwen-built enrichment store open, built only from snapshots that would have been available *before* that turn (no future leakage). It is logged and never sent.

Record per turn: needed-line recall against the labels written before any package was built; tokens per slice (in particular whether where_we_are is present at all; the normal package still drops it at the cap, with measured deterministic totals such as 6,004 and 6,617 tokens and `where_we_are` dropped); consecutive-share; verifier pass or fail (target: zero locked-hash mismatches, zero invented IDs, always under 8,000); **live build latency** (target: stays in milliseconds, no model call); and a short cold reading of a few side-by-side packages, labeled as reading cold, not living a call on them.

Pass bar to propose a live-consumption trial (still Drayden's switch to flip): zero verifier failures on the replay set; live latency not materially worse than the normal package; and the enriched package captures more of the needed lines, or spends the 8,000-token cap on clearly more relevant lines, without stale or off-topic padding. Per Drayden's 11:49 AM reasoning, if the results are good enough he may skip a lookup-table check; if Qwen proves wrong, the embeddings baseline is run then.

## 8. Resource budget on the box
Checked Nov 27, about 11:40 PM MST (options doc): 8 vCPU Intel Xeon (AVX-512, AMX), 15 GiB RAM, about 8.4 GiB available, no swap, load average about 3.3, other live jobs sharing the machine. At about 10:51 AM MST Nov 28, with no cortex model loaded, `free` showed about 11 GiB available (4.5 GiB used, 10 GiB buff/cache, 546 MiB free). Those two figures are both snapshots, not a guarantee of headroom at job start.

Budget for after-processor jobs:

- **Priority:** nice 19, ionice idle, 2 threads, as already used. Never raise priority to finish faster.
- **Qwen 4B (phase 1):** allow start only when the guards are clear **and** a start-of-job measurement shows enough available memory to hold about 6.0 GiB RSS without starving audio or supervisor jobs. If not, skip the pass or use the 1.5B fallback; do not evict live work.
- **Virtual memory cap:** keep the existing 12,000,000 KiB cap (the 7,000,000 KiB cap failed to allocate during the first setup).
- **Competition with audio:** demonstrated risk. A RED opened at 11:59:17 PM MST Nov 27 while the 4B was inferencing during a live call; the guard killed the server within about 2 seconds. Cause was not proven. The after-processor simply must not be running then.

Usage-limit note: the working limit was 72% until Tuesday, December 1, 2026, 8:48 AM MST (as of Nov 28 morning). The replay baseline spends local compute, not frontier tokens.

## 9. Phased rollout
**Phase 0 (v0.1, 10:55 AM MST).** Design only.

**Phase 1: Qwen3-4B only, small, shadow-only (approved 11:45 AM MST; this document revised 2:30 PM MST; 12-ID cap applied 3:07 PM MST).** The after-processor is the already-downloaded Qwen3-4B-Instruct-2507 Q4_K_M, run only after calls or when no call is live, guarded as in section 3. There is no embeddings stage and no duplicate build. The shadow hook builds the normal and enriched packages side by side and logs both; only the normal package goes to the frontier model. Live flags stay false. Steps:

1. **20-turn replay baseline on the unchanged (25-ID) configuration** — finished 2:50:28 PM MST. Log: `context_cortex/shadow_logs/shadow_run_baseline_2026-11-28.jsonl`. Results: `design/context_cortex_baseline_results_2026-11-28.md`. It was restarted from turn 1 at Drayden's direction (11:19 AM MST) after the earlier partial run was archived as invalid.
2. Review of that baseline with Drayden (recall, consecutive-share, latency, verifier results, cold reading) remains open (section 10).
3. **12-ID cap with required reason codes, and a required recent-turn ID when recent turns exist,** applied at 3:07 PM MST by Iris under authority Drayden delegated (sections 5 and 10). Shadow/after-processor only. No replay or rescore of the capped variant was run at the time of the cap; a later comparison against the 25-ID baseline remains open.

**Phase 2: live consumption of the store, only with Drayden's approval.** The live packager may read a validated store. There is still no live inference. Fallback remains the unenriched deterministic package.

**If Qwen proves wrong.** Run the embeddings-only baseline then, compare, and restructure (Drayden's fallback, 11:48 AM MST).

**Later, optional API path (not this phase).** If Drayden later chooses to add one, it plugs in as another after-processor backend behind the same store schema, the same guards, and the same verifier. It still must not run on the live turn path. Locked slices still never leave the box. Outputs must be labeled `api` so they are not confused with Iris's local work. Any later API trial would also have to answer, at that time, whether his verbatim words may leave the box, and would use a paid tier only. No key is used now.

## 10. Decisions only Drayden can make
**12-ID cap — decided.** On Saturday, November 28, 2026, at 3:07 PM MST, Iris applied the 12-ID cap with a required short reason code per pick, under authority Drayden delegated at that time. Reasoning, from the finished 20-turn baseline: mean consecutive-ID filling 0.77; 15 of 19 cortex turns maxed out at 25 IDs; three different asks (`488d4e67#28`, `#32`, `#40`) produced identical picks; a cap plus reasons forces selection and makes picks auditable, and shorter output should cut truncation fallbacks like `#6`'s 300-token cap hit. The same decision requires at least one recent-turn ID when recent turns exist (the cortex had dropped them on 9 of 19 turns). Applied to the shadow/after-processor only: `cortex_config.json` (`max_order` 12, `require_reason`, `require_recent_when_present`), the prompt, the JSON schema, and the verifier (picks without a valid reason fall back cleanly). Live flags `shadow_enabled_live` and `use_for_live_packets` remain false. The deterministic packet builder was not touched. No replay or rescore was run. See section 5.

Still open:

1. `GUEST_HERE`: skip the after-processor entirely (my recommendation) or only blank tone tags.
2. Review of the finished 20-turn 25-ID baseline (`design/context_cortex_baseline_results_2026-11-28.md`), and later a comparison against this capped variant (not run at the time of the cap).
3. Whether to freeze a snapshot of `hot/pinned.md.prev` and rerun the 20-turn baseline. The live file was rewritten at 2:27 PM MST during the run, so the pinned slice and some labeled P lines are not a clean comparison.
4. Whether to add a simple no-model rule that always includes `where_we_are` (up to its slice budget) in the live deterministic package. The baseline found the code packet dropped that slice on all 20 turns; a source-order fill up to 1,400 tokens would have held every still-valid labeled line (a rough control, not run through the verifier). Another executor is editing the deterministic packager; this item is for him, not a change in the cortex.
5. Whether, and when, to put fast-lane hits in the live view. The fast lane was built in shadow on Saturday, November 28, 2026, at about 3:18 PM MST, at Drayden's direction on call bc8fb9dd (section 11, "Shadow build"). Its hits are logged only; the live view is unchanged.
6. Any later switch to live consumption of the slow-lane store. Nothing the after-processor builds is used live until he reviews the shadow logs and says so.
7. Whether, in a later phase, to add an optional API backend. Current phase is local only, for isolation.


## 11. Two lanes: fast (in-call) and slow (post-call)
On Saturday, November 28, 2026, at about 2:46 PM MST, Drayden agreed (chat t3097u / t3098u) that the context cortex has two lanes. The fast lane was built in shadow at about 3:18 PM MST (see "Shadow build" below); the slow lane is as described in sections 0 to 9. The hot cache is already on the box (`/workspace/iris/hot_cache`, built earlier the same afternoon, call ed23df2e, approved 2:24 PM MST); the fast lane reads it in shadow, and the slow lane is not yet wired to it.

The **hot cache is the raw layer underneath both lanes.** It is an append-only store of full closed-call transcripts and key context, on Iris's computer, searched with `/workspace/iris/hot_cache/hc find` or, in its fastest raw form, `rg -i -F` over `hot_cache/segments/` (the cache's own how-to, `RECALL_FIRST.md`, states about 5 ms for that form; not re-measured here). Records include relay dumps (kind `relay`), PC capture logs (`raw-final`, `raw-variant`), app-rendered calls, and epicenter closed copies. A pointer line names the call id, kind, MST start and end, and the byte range in a segment file. A call that is live is not in the cache until it closes; the live thread stays in the epicenter. The cache is never edited by hand and raw segments are never rewritten.

### Fast lane (in-call, every turn, no model)
Take key words from Drayden's current turn and search the hot cache for matching raw lines. Put the top few hits, each with its call id and MST time, into Iris's view before she answers. No language model, and no llama-server, on this path. It has to stay cheap enough not to delay the answer or compete with live audio (nice 19, no heavy work on the cores).

**Query source.** Prefer the raw PC capture of his speech for the key words. The call relay paraphrases, and a search on the paraphrased wording will miss the lines he actually said. If the raw line is not yet available, fall back to the relay text for that turn and say so in the log; do not invent words.

**Search.** Exact match first: `hc find` (all words must be on the line, case-insensitive) or `rg -F` over `segments/`. Prefer hits from `raw-final` / `raw-variant` when the same moment exists as a relay line. A small, closed, no-model method picks the key words (content words from the raw line, not a second model). Rank is exactness, then recency (newest call first, which is already `hc find`'s default). "Top few" is a small fixed cap, enforced in code, not by a model; the exact cap is an implementation choice left open.

**What Iris sees.** Each hit is the verbatim raw line, its call id, and its MST timestamp. No paraphrase of him, no summary in place of the line. If the search is empty, slow, or errors, she answers without the hits and the miss is logged. The live epicenter is not replaced; this is a few past raw lines beside it, so her perception can catch a callback he is making to something already said.

**Goal, in his words:** help Iris's perception get back into the conversation with him quicker.

This lane is agreed as an in-call path. It is not in the live view until he approves a first use (section 10).

**Shadow build (Saturday, November 28, 2026, about 3:18 PM MST, call bc8fb9dd).** At Drayden's direction (3:11 PM MST: everything up to, but not including, the pipe into the Grok bot), the fast lane was built and runs in shadow beside the deterministic packager on every live call turn. Code: `shadow_pipeline/fast_lane.py` and `shadow_pipeline/shadow_watcher.py`; review with `shadow_pipeline/review.py`; log `logs/shadow_pipeline/shadow_turns.jsonl`. Implementation choices left open above were settled as follows. Key words: up to five content words of four or more characters, stop words and fillers removed, longest first; a single key word under seven characters is a logged miss. Search: one `rg -F -i` over `segments/`, read-only. Rank: number of key words on the line, then newest record, then kind (`raw-final` and `raw-variant` ahead of `relay`, ahead of `app-render`); identical lines appear once; at most five hits and 600 tokens. Query source: the box's streaming recognizer on the PC mic channel (raw words) is preferred; each relayed request is also packaged and labelled `relay`, so raw and paraphrased queries can be compared. The fast lane and the message are reserved off the 8,000-token cap first. Measured on the first live turns of call bc8fb9dd: search about 10 ms median and under 100 ms at worst; packet build under 1 ms; the packet is ready about 5 s after his last word, which is the turn-end wait, not processing. Known limits: the PC mic also carries other speech in the room, so some shadow turns are not addressed to Iris; and on every turn so far `where_we_are` was dropped at the cap (see item 4 in section 10). No language model and no llama-server are on this path, and no transport is called.

### Slow lane (post-call): the Qwen 4B after-processor
This is the after-processor already designed in sections 0 to 9. After a call closes, or in a quiet gap when no call is live and no audio RED is open, Qwen3-4B-Instruct-2507 weighs which past moments matter and leaves richer notes. Those notes are for the fast lane to find next time: pointers back into the hot cache (call id, MST time, segment and byte range, reason code) and short tags, not a rewrite of his words and not a substitute for the raw line. Prefer append-only records in or next to the hot cache so `hc find` / `rg -F` can see them; do not rewrite segments. Locked identity slices are still never sent to the model (section 6). Guards, flags, and the shadow hook are unchanged: the slow lane still does not run during a live call, and nothing it builds is used live until he reviews the logs and says so.

The 20-turn baseline (results in `design/context_cortex_baseline_results_2026-11-28.md`, finished 2:50:28 PM MST) is the starting evidence for this lane. Its main limits — a sample of six scorable turns, consecutive-ID filling, and a pinned file that changed mid-run — still stand.

### How the two lanes share the cache
The fast lane only reads. The slow lane only appends notes that point at raw lines already in the cache. Neither lane is the store of what was said; the cache is. A miss in the fast lane is a cheap miss, not a reason to call Qwen mid-turn.

## Sources for figures in this document
- Shadow records: `/workspace/iris/jobs/voice-ownership/context_cortex/shadow_logs/shadow_run.jsonl` (10 lines: run 1 turn 0, run 1 fallback, eight run-2 cortex turns through `488d4e67#0`).
- Labels: `shadow_logs/needed_lines_labels.json`.
- First-run write-up: `design/context_cortex_shadow_run_2026-11-27.md` (covers run 1 only; warm-cache figures in that file were still estimates and are replaced by measurements above).
- Options research (Nov 27): `design/context_cortex_options_2026-11-27.md` (IFEval and JSON-pilot citations, API price tables retained only as background for a later optional path, box inventory, 92 ms embed data point).
- Decision record: `/workspace/opentrain/ai-memory/transcripts/relay/8f602fd3.relay.txt`, 11:41-11:50 AM MST Nov 28 (quotes in section 1).
- Config and budgets: `context_cortex/cortex_config.json`.
- This turn did not re-fetch those web sources and did not run a new bench.
- Two-lane agreement: Drayden, 2:46 PM MST Nov 28, chat t3097u / t3098u (quoted goal in section 11).
- Hot cache how-to and layout (read 3:00 PM MST, no writes): `/workspace/iris/hot_cache/RECALL_FIRST.md` and `hc --help`.
- Baseline results (20 of 20, finished 2:50:28 PM MST): `design/context_cortex_baseline_results_2026-11-28.md`.
