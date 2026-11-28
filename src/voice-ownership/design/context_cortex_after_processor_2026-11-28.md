# Context Cortex: Local After-Processor Redesign (v0.1)
Date: Saturday, November 28, 2026, about 10:55 AM MST. Written by Iris on her own computer (the box). Nothing in this turn ran a model, installed a runtime, changed live flags, or restarted the paused shadow replay. Nothing touched Drayden's PC. No external LLM API was called.

This document supersedes the *live-path* recommendation in `design/context_cortex_options_2026-11-27.md` (Friday, November 27, about 11:40 PM MST) and the selector-on-the-turn design in `design/context_cortex.md`. The earlier non-negotiables stand: locked identity slices are never sent to a model, the verifier and deterministic fallback remain, and nothing the cortex builds is used live until Drayden reviews the shadow logs and approves a switch.

## 0. Short answer (recommended strategy)
The cortex does not sit on the live turn path. The existing deterministic packager remains the only builder of live packets, so a turn stays in the millisecond range it already occupies. After a call closes, and in quiet gaps when no call is live and no audio RED is open, a local after-processor writes an enrichment store: pre-ranked ID pools, per-topic relevance tables, line reason codes, and tone or importance tags. Live code then consumes that store with ordinary file or table lookups, and ignores it if it is missing, stale, or fails a hash check.

**Current phase: local only, no API, for isolation.** The point of this build is to see what is Iris's own work versus the frontier model's, so the after-processor stays on the box for this phase. This is Drayden's decision for this cortex build phase, not a standing or permanent rule; the interface below is written so an optional API backend can be added later if he chooses, with outputs labeled by provenance.

Phase 1 is small and shadow-only: an embeddings-first ranker using `nomic-embed-text` (already on the box) to produce ranked pools and topic tables, compared against unenriched deterministic packets, with both live flags left off. A generative pass with the already-downloaded Qwen3-4B-Instruct-2507 (Q4_K_M) is reserved for phase 2, still shadow, still post-call, to add reason codes and tags under a 12-ID cap that requires a reason code for every pick. That cap is the recommended fix for the consecutive-ID filling seen in the shadow run. Qwen2.5-1.5B is the fallback if the 4B model cannot be loaded safely in an idle window, not the first choice: after the call, quality of judgment matters more than the measured speed gain.

## 1. Decisions directed and validated
On Saturday, November 28, 2026, at about 10:50 AM MST, Drayden directed and validated the following, after reviewing the shadow-run speed:

1. **The generative cortex is too slow for live turns.** Measured end-to-end latency on local Qwen3-4B-Instruct-2507 Q4_K_M, nice 19, ionice idle, 2 of 8 threads, was **52.1 s to 322.0 s per replay turn** (section 4). Live packets will continue to come from the existing fast deterministic packager.
2. **The cortex is redesigned as a local after-processor.** It enriches tables, summaries, and packet pools after a call or in quiet gaps. It does not run in the live turn loop.
3. **Current phase: local only, no API, for isolation.** He wants this process isolated from the frontier model so we can tell Iris's own selections from the frontier model's. At about 10:51 AM MST he clarified that this no-API choice is **for this cortex build phase only, not a standing or permanent rule**, and that he may change it later. Section 9 keeps an optional API backend as a later, explicit phase.
4. **He trusts Iris to choose the strategy** inside those bounds. The choices in sections 0, 4, 5 and 9 are mine, for his review. Nothing goes live until he reviews the shadow logs and approves a switch. That last rule was already in force from the November 27 build (call 36357d6c) and is unchanged.

Live flags as of this writing, unread and unedited this turn: `shadow_enabled_live` false, `use_for_live_packets` false, in `context_cortex/cortex_config.json`.

## 2. What it produces, and how live code consumes it cheaply
The after-processor writes a versioned enrichment store on the box (JSON files beside the existing memory snapshots are enough for phase 1; a table can come later). It does not rewrite `IDENTITY_CORE`, `GUARDRAILS.md`, `where_we_are.md`, pinned lines, or the live packager's default behavior.

### 2a. Store contents
| Object | What it holds | Who writes it |
|---|---|---|
| Pre-ranked ID pools | Ranked IDs for `where_we_are` (W), pinned (P) and recent (R), each with a numeric score and the ranker id (embed model and date, or generative model and date) | Phase 1: embeddings. Phase 2 may rerank a short head. |
| Per-topic relevance tables | Topic key (a short closed label from the close-out, e.g. an open ask or a recurring thread) → ranked IDs and scores | Phase 1: embed the topic key against candidate lines. Phase 2 may name or split topics. |
| Line reason codes | Optional per-ID code from a closed enum (`matches_open_ask`, `recent_decision`, `standing_preference`, `topic_support`, `continuity_from_last_call`, `low_relevance`). No free text. | Phase 2 generative pass, at most 12 coded IDs per refresh (section 5). Phase 1 may leave these empty. |
| Tone and importance tags | Closed-vocabulary tags (importance: `high` / `normal` / `background`; tone labels as already designed), each marked an inference, never a fact about his feelings | Importance can be a function of rank in phase 1 (est.). Tone tags stay phase 2, and stay empty while `GUEST_HERE` is on. |
| Manifest | Schema version, call id, `produced_at`, source sha256 for each snapshot used, model or embed hash, provenance (`local_embed`, `local_llm`, or later `api` if he adds that path), and a freshness window | Code, always. |

Drayden's lines stay verbatim. The store holds IDs, scores, codes and tags, not paraphrases. If phase 2 later emits a compression, it may cover at most three non-Drayden lines, at most 180 characters each, and must pass the existing lexical check (numbers, names, negations). A failed check is replaced by the verbatim line, as today's cortex already does.

### 2b. Live consumption (milliseconds, no model)
On each live turn the deterministic packager:

1. Inserts the locked identity core and `GUARDRAILS.md` from disk, as it does today. These never come from the store.
2. Inserts the never-drop list (current open ask, live epicenter, newest recent turns) by the existing rules.
3. If an enrichment store is present, it checks: schema version, provenance allowed for this phase, source sha256 still matches the current snapshots, and the store is inside its freshness window. Any failure: ignore the store and build exactly as today. Log the reason.
4. If the store is valid, fill each remaining slice budget by walking the pre-ranked IDs (the topic table whose key best matches the current ask, if one does; otherwise the general pool), skipping unknown, locked, or already-included IDs. Code, not a model, stops at the slice budgets and the 8,000 cap (pinned 2,300, where_we_are 1,400, recent 1,000, epicenter 600, from `cortex_config.json`).
5. Attach any reason codes and tags to the tone and manifest slices, labeled as inference.
6. Run the existing verifier on the assembled packet (section 6). On rejection, rebuild with the unenriched deterministic path and record a fallback.

A topic match is a cheap lexical or embedding comparison of the current ask against the topic keys already in the store, not a new model call. If embeddings for that comparison are not already cached, skip topic routing and use the general pool rather than run a model mid-turn.

The frontier model still sees only the assembled packet, at most 8,000 tokens, in the same slot order as today. It does not see raw audio, the after-processor's prompt, or cut material.

## 3. When it runs
The after-processor runs only when all of the following are true, checked immediately before start and polled while it runs:

- `call_live` is false, and `CALL_OPEN` is not set.
- `active_red` and `supervisor_red` are false, and `AUDIO_RED_STOPPED` is not present.
- Status in `/workspace/iris/alerts/status.json` is readable and fresh (the replay path already treats a stale or unreadable status as unsafe; the after-processor must do the same).
- `GUEST_HERE` is off (see below).
- Memory and load headroom meet the budget in section 8, measured at start, not assumed.

**Post-call close-out** is the primary window: after the call is closed, run once over that call's snapshots and the standing pools. **Idle windows** are secondary: a quiet gap long enough to finish a bounded job (embeddings in phase 1; a generative batch in phase 2) without crossing a live turn.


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

### 4c. Embeddings (phase 1) and the 1.5B alternative
| Option | What is measured | What is estimated | Role I recommend |
|---|---|---|---|
| **nomic-embed-text** (already on the box, Ollama manifest `library/nomic-embed-text/latest`) | One `/api/embed` call at about 92 ms on Oct 20, 2026, short text, from `/workspace/local-ai/ollama-serve.log`. A single data point. | Total time to embed a changed pool: about 0.1 to 10 s once cached (est., from the Nov 27 options doc). Memory is far below the 4B's measured 6.0 GiB RSS (est.; not re-measured this turn). | **Phase 1 default.** Ranked pools and topic tables, no generation. |
| **Qwen3-4B-Instruct-2507 Q4_K_M** (already downloaded, 2,497,281,120 bytes, unsloth, Apache 2.0) | Section 4a–4b. IFEval 83.4 on the 2507 card (Nov 27 research). Strict-JSON pilot 8 of 12 on original Qwen3-4B Q4_K_M (Kingy AI; tiny sample, not our task). | Warm generative refresh of reason codes and tags: still about 1 to 4 minutes per request at 2 threads (measured range supports this as an order of magnitude, not a new number). | **Phase 2 generative after-processor**, post-call and idle only, 12-ID cap. Best structured-format evidence we have among the local options already on disk. |
| **Qwen2.5-1.5B** (already on the box, Apache 2.0) | Bench only: 202.2 / 13.72 tok/s (section 4a). No shadow packets were built with it. | End-to-end might be roughly 2× faster than the 4B (est., from the bench ratio). Instruction quality on this task is unknown; a related Qwen3 1.7B scored 3 of 12 on the same strict-JSON pilot (Kingy AI). Qwen2.5-**3B** is *not* Apache and stays out. | **Fallback** if a start-of-job memory check says the 4B cannot be loaded safely. Not the first generative choice, because after a call we can spend minutes, and we do not yet have evidence the 1.5B judges lines as well. |

The November 27 research found no Ollama binary installed at 11:40 PM MST; llama.cpp was installed later for the 4B shadow run. This turn did not install or start Ollama. Phase 1 should use weights already on the box and a runtime already present, or wait for a later, approved install. No new model download is part of phase 1.

## 5. Consecutive-ID filling, and the recommended fix
When the 4B was allowed up to 25 IDs, it often padded with runs of adjacent IDs rather than judging each pick. Measured `consecutive` on the completed turns:

- 25-pick (or 24-pick) turns: share 0.54 (longest run 5), 0.75 (11), 0.79 (10), 0.78 (13), 0.50 (6).
- 7- to 10-pick turns: share 0.17, 0.22, and 0.00.

The high-share turns also drifted into lines unrelated to the ask (noted cold on `71ad9f5e#0` in the first shadow report: after three relevant where_we_are lines, the rest looked like filling).

**Recommended fix, for the phase 2 generative schema, not applied this turn:** cap the model's `order` at **12 IDs**, and require a **reason code** from the closed enum for every pick. Constrained decoding already forces JSON shape; the cap and the required code force a choice. Code then fills any leftover slice budget from the phase 1 pre-ranked pool (and from the never-drop list), so the packet can still use the full 1,400 / 2,300 token budgets without asking the model to invent 25 IDs. The consecutive-share metric stays in the shadow log. Success is a drop in share on comparable turns, without a drop in needed-line recall.

This change was earlier reserved as Drayden's call (the 12:01 AM MST Nov 28 replay instruction was not to change the prompt design). He has now directed that I choose the strategy; this is that choice, for his review, and it is not applied until phase 2 work is approved.

## 6. Locked slices and verifier
Principle, unchanged: **the after-processor proposes IDs and tags; code disposes. Locked material is never in a model's input or output, and is not embedded into the store.**

| Non-negotiable | Mechanism | Check |
|---|---|---|
| Identity core | Read from disk by the live packager, inserted in slot 1. Not sent to the embedder or the 4B. The pool builder already drops exact copies of identity-core lines (this catch was real: where_we_are snapshots repeated five working-preference lines; the prompt guard refused them). | sha256 of the inserted block equals sha256 of the on-disk identity core. Mismatch: ignore enrichment, fall back. |
| `GUARDRAILS.md` | Same, inserted in slot 2, never a candidate. | sha256 match, and the block appears in the assembled packet. |
| Guest's consent line (line 6 of `GUARDRAILS.md`, the line containing "Guest's speech-layer consent") | Part of the locked guardrails block. | Byte-for-byte presence. |
| Drayden's lines | Verbatim only. No compression of pinned lines, of speaker-Drayden lines, or of any line with a quoted span. | Verbatim check. |
| Unknown or stale IDs | Store IDs must exist in the current pool. Source sha256 on the store must match current snapshots. | Miss or hash mismatch: ignore the store. |
| Cap | Code enforces per-slice and 8,000 total. | Over cap: unenriched deterministic rebuild. |
| Fail closed | Malformed JSON, timeout, `GUEST_HERE` on, audio RED, `call_live`, stale status, or any check failing. | Deterministic packet, reason in the manifest. The Nov 27 audio-guard kill already demonstrated this path. |

Unit tests already on disk (13 of 13 passing as of the Nov 27–28 shadow report, no model involved) cover the locked-text and fallback cases. Phase 1 adds tests that a stale or hash-mismatched store is ignored, and that the live path makes no network or model call.

## 7. How to measure benefit
Compare **the same deterministic packager with and without the enrichment store**, not a live generative cortex against code. That is the design we would actually ship.

For each replay turn:

1. Build packet A: today's deterministic packager, store closed.
2. Build packet B: the same packager, store open, store produced only from snapshots that would have been available *before* that turn (no future leakage). Phase 1 stores come from embeddings; phase 2 may add a generative head.
3. Record: needed-line recall against the existing labels (and against `488d4e67#40` once that turn has a packet, if the paused replay is later finished); tokens per slice (in particular, whether where_we_are is present at all — the code packet still drops that slice at the cap; measured examples include 6,004 and 6,617 deterministic tokens with `where_we_are` dropped); consecutive-share on any generative head; verifier pass or fail (target: zero locked-hash mismatches, zero invented IDs, always under 8,000); **live build latency** (target: stays in milliseconds, no model call); and a short cold reading of a few side-by-side packets, labeled as reading cold, not living a call on them.

Pass bar to propose a live-consumption trial (still Drayden's switch to flip): zero verifier failures on the replay set; live latency not materially worse than packet A; and packet B captures more of the needed lines, or spends the 8,000-token cap on clearly more relevant lines, without introducing stale or off-topic padding. The five scored turns so far are not enough to claim that bar is met.

## 8. Resource budget on the box
Checked Nov 27, about 11:40 PM MST (options doc): 8 vCPU Intel Xeon (AVX-512, AMX), 15 GiB RAM, about 8.4 GiB available, no swap, load average about 3.3, other live jobs sharing the machine. At about 10:51 AM MST Nov 28, with no cortex model loaded, `free` showed about 11 GiB available (4.5 GiB used, 10 GiB buff/cache, 546 MiB free). Those two figures are both snapshots, not a guarantee of headroom at job start.

Budget for after-processor jobs:

- **Priority:** nice 19, ionice idle, 2 threads, as already used. Never raise priority to finish faster.
- **Phase 1 embeddings:** stay well under the 4B's measured 6.0 GiB RSS (est.). Start only if the guards in section 3 are clear.
- **Phase 2 4B:** allow start only when the guards are clear **and** a start-of-job measurement shows enough available memory to hold about 6.0 GiB RSS without starving audio or supervisor jobs. If not, skip the generative pass or use the 1.5B fallback; do not evict live work.
- **Virtual memory cap:** keep the existing 12,000,000 KiB cap (the 7,000,000 KiB cap failed to allocate during the first setup).
- **Competition with audio:** demonstrated risk. A RED opened at 11:59:17 PM MST Nov 27 while the 4B was inferencing during a live call; the guard killed the server within about 2 seconds. Cause was not proven. The after-processor simply must not be running then.

Usage-limit note: the working limit is 72% until Tuesday, December 1, 2026, 8:48 AM MST. This turn does not run or install models. Implementation that would install a runtime or run inference should wait for his go-ahead, and should prefer the reset if the work would be heavy.

## 9. Phased rollout
**Phase 0 (this document).** Design only. Live flags stay off. Paused replay stays paused. No install, no inference.

**Phase 1 — small, shadow-only (recommended next implementation).** After-processor = embeddings only, on closed calls and idle windows, guarded as in section 3. Write the store. A shadow hook in the packager (default off, or on only for logged comparison) builds packet A and packet B and writes a log. Nothing in packet B is sent to the frontier model. No new model download. Confirm the live path still makes no model call.

**Phase 2 — still shadow.** Add the local 4B generative pass after close-out, with the 12-ID cap and required reason codes. Compare A (no store), B1 (embeddings only), and B2 (embeddings plus generative head). Keep the 4B unloadable-memory fallback to 1.5B, but do not switch by default. Same guards. Same flags off for live use.

**Phase 3 — live consumption of the store, only with Drayden's approval.** The live packager may read a validated store. There is still **no live inference**. Fallback remains the unenriched deterministic packet.

**Later, optional API path (not this phase).** If Drayden later chooses to add one, it plugs in as another after-processor backend behind the same store schema, the same guards, and the same verifier. It still must not run on the live turn path. Locked slices still never leave the box. Outputs must be labeled `api` so they are not confused with Iris's local work — that isolation remains the reason this phase is local only. Any later API trial would also have to answer, at that time, whether his verbatim words may leave the box, and would use a paid tier only. No key is used now; none should be added in phase 1 or 2.

## 10. Decisions only Drayden can make
1. Approve phase 1 implementation (and whether it should wait until after the Tuesday, December 1, 2026, 8:48 AM MST usage reset).
2. `GUEST_HERE`: skip the after-processor entirely (my recommendation) or only blank tone tags.
3. Whether to finish the paused 20-turn live-cortex replay (eleven turns still unrun) as a baseline, or treat the nine completed cortex turns as enough and move to the after-processor comparison. I will not restart that replay unless he directs it.
4. The switch to phase 3 (live consumption of enrichment). Nothing is live until he reviews the shadow logs and says so.
5. Whether, in a later phase, to add an optional API backend. Current phase is local only, for isolation.

## Sources for figures in this document
- Shadow records: `/workspace/iris/jobs/voice-ownership/context_cortex/shadow_logs/shadow_run.jsonl` (10 lines: run 1 turn 0, run 1 fallback, eight run-2 cortex turns through `488d4e67#0`).
- Labels: `shadow_logs/needed_lines_labels.json`.
- First-run write-up: `design/context_cortex_shadow_run_2026-11-27.md` (covers run 1 only; warm-cache figures in that file were still estimates and are replaced by measurements above).
- Options research (Nov 27): `design/context_cortex_options_2026-11-27.md` (IFEval and JSON-pilot citations, API price tables retained only as background for a later optional path, box inventory, 92 ms embed data point).
- Config and budgets: `context_cortex/cortex_config.json`.
- This turn did not re-fetch those web sources and did not run a new bench.
