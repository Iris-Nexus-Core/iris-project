# Context Cortex: Options, Comparison and Recommended Path (v0.1)
Date: Friday, November 27, 2026, about 11:40 PM MST. Requested by Drayden on call 36357d6c. Builds on `design/context_cortex.md` (11:12 PM: selector-not-rewriter, locked slices bypass by hash, provenance per line, verifier with fallback, shadow mode).
Research only. No model was run, no config, packager code, IDENTITY_CORE, GUARDRAILS.md or where_we_are.md was edited, nothing touched the PC. Prices and specs were read from the web on 2026-11-27 (sources at the end). **Every figure marked "est." is my estimate, not a measurement. Where a number was not found, it says "not found".**

## 0. Short answer
- **Recommendation:** do not replace the deterministic packager. Put a *selector* in front of it (the cortex proposes line IDs; code enforces budgets, locked slices and the cap; the deterministic packager stays as permanent fallback).
- **Start without a language model:** line-level selection by recency plus embedding similarity (nomic-embed-text is already on the box). Only add a small generative model if shadow mode shows the embedding selector missing lines that matter.
- **Local CPU generation is too slow per turn on this box** (est. 1 to 4 minutes cold for a 3B to 4B model reading 8k tokens). It only works precomputed in the background, with a cached prefix, one turn behind.
- **Cheap API is fast enough but not free of cost or privacy questions:** about $0.001 to $0.003 per packet if the model returns line IDs only (est.), and Drayden's raw words would leave the box.
- The real gain is **relevance, not tokens**: the frontier model still gets at most 8,000 tokens. Today the 8,000 cap drops all of where_we_are (measured earlier: 10,170 down to 6,522 tokens). A selector keeps the 1,400 most relevant tokens of it instead of none.

## 1. Candidate models
### 1a. What this box can run (checked, read-only)
| Item | Finding |
|---|---|
| CPU | 8 vCPU Intel Xeon with AVX-512 (VNNI, BF16, FP16) and AMX (bf16, int8). No GPU. |
| RAM | 15 GiB total, about 8.4 GiB available at check time (other jobs share it). No swap. Load average about 3.3, so inference would compete with live jobs. |
| Disk | 28 GB free on /workspace's disk (79% used). |
| Models on disk | `~/.ollama/models` (3.1 GB): llama3.2:3b, qwen2.5:1.5b, nomic-embed-text. |
| Runtime | **No Ollama or llama.cpp binary is installed now** (no ollama process, port 11434 not answering; only ctranslate2 4.8.5 and onnxruntime 1.32 in Python). `/workspace/local-ai` is the older Ollama-based companion; its last log lines are from Oct 21. Running any local model needs a runtime install first (a download, not a build). |
| Embeddings | `/workspace/local-ai/ollama-serve.log` shows one /api/embed call at about 92 ms (Oct 20, short text). A single data point. |

**Latency basis.** I have no measurement on this box. I used third-party llama.cpp CPU numbers (Q4_K_M, 4 to 6 threads, an 8 GB VM with an unnamed CPU): Llama 3.2 3B about 57 to 73 tokens/s prompt processing and 13 to 14 tokens/s generation; Gemma 2 2B 76 and 15; DeepSeek-R1-Distill-Qwen 1.5B 120 and 26; Phi-3.5 mini 3.8B 35 and 11. This Xeon has AMX and could be faster, and busy cores could make it slower. Treat as order of magnitude only.

### 1b. Local candidates (cost per call is $0 marginal; electricity not measured)
Assumed design call: about 8,000 tokens in (candidate pool only, locked slices not sent) and about 300 tokens out (line IDs). The spec's 10k in / 6k out case is in 1d.

| Model | Params | Cold latency, 8k in / 300 out (est.) | Warm-prefix latency, about 500 new in / 150 out (est.) | Instruction / structured evidence | License | Notes |
|---|---|---|---|---|---|---|
| Qwen3.5-0.8B | 0.8B | about 40 s (scaled guess from 1.5B) | about 5 s | IFEval 52.1 non-thinking (Qwen card) | Apache 2.0 | Too weak: below the others on every instruction test shown. |
| Qwen3.5-2B | 2B | about 80 to 125 s | about 10 to 17 s | IFEval 61.2 non-thinking, 78.6 thinking (Qwen card) | Apache 2.0 | Hybrid architecture; whether Ollama or llama.cpp runs it well is **not verified**. |
| Qwen3-1.7B | 1.7B | about 80 to 125 s | about 10 to 17 s | IFEval 68.2 non-thinking (Qwen3.5-2B card table). Strict-JSON pilot: 3 of 12 (Kingy AI) | Apache 2.0 | Weak at strict format unconstrained. |
| Qwen2.5-1.5B (already on box) | 1.5B | about 70 to 100 s | about 8 to 14 s | IFEval **not found** | Apache 2.0 | Qwen2.5-**3B** is *not* Apache (non-commercial research license); avoid. |
| Llama 3.2 3B (already on box) | 3.21B | about 135 to 165 s | about 18 to 20 s | IFEval 77.4 bf16 (Meta card). 1B scores 59.5 | Llama 3.2 Community License | 128K context (8K for quantized builds per Meta). |
| SmolLM3-3B | 3B | about 135 to 165 s | about 18 to 20 s | IFEval 76.7 no-thinking (HF card) | Apache 2.0 | 64K native context. |
| Phi-4-mini | 3.8B | about 255 s (Phi-3.5-mini proxy) | about 25 s | IFEval 70.1 (Microsoft card via third party), 69.3 independent | MIT | Slowest per quality here. |
| Qwen3-4B / Qwen3-4B-Instruct-2507 | 4B | about 200 to 260 s | about 22 to 28 s | 2507 card IFEval 83.4. Original Qwen3-4B Q4_K_M strict-JSON pilot: **8 of 12** (Kingy AI) | Apache 2.0 | Best evidence among 4B models that it can hold a format. 262K context. |
| Qwen3.5-4B | 4B | about 200 to 260 s | about 22 to 28 s | IFEval 89.8, IFBench 59.2 (Qwen card; mode not labeled in the table) | Apache 2.0 | Newest; runtime support not verified. |
| Gemma 4 E2B / E4B | 2.3B / 4.5B effective | about 100 to 130 s / about 220 s | about 12 to 18 s / about 25 s | IFEval 94.6 / 96.7 as listed on gemma.ai (a mirror, **not checked against Google's card**); one source gave E4B IFBench 44 | Apache 2.0 | Treat the IFEval figures with caution. |
| Gemma 3 1B / 4B | 1B / 4B | about 40 s / about 220 s | | IFEval 80.2 / 90.2 (gemma.ai) | Gemma Terms of Use (use policy attaches to derivatives) | Custom license; avoid if a plain license is wanted. |
| Ministral 3 3B (open weights) | 3B | about 135 to 165 s | | IFEval **not found** | Apache 2.0 | Designed for edge; fits under 8 GB quantized (Mistral). |
| nomic-embed-text (no generation) | embedding model | not applicable: one embed per line, tens to hundreds of ms (est.) | | Not an instruction model; ranks by similarity only | (already on box) | Option B below. |

### 1c. Cheap API candidates
Prices are per 1M tokens, list price, standard tier.

| Model | Price in / out | Cost per call, spec case 10k in / 6k out | Cost per call, ID-only case 8k in / 400 out (est.) | Latency | Structured evidence | Notes |
|---|---|---|---|---|---|---|
| Gemini 2.5 Flash-Lite | $0.10 / $0.40 | $0.0034 | $0.0010 | **not found** | Google positions it for classification and simple extraction | **Existing users only** since Sep 18, 2026 (Google); Google points new projects to 3.5. |
| Gemini 3.5 Flash-Lite | $0.30 / $2.50 (thinking tokens billed as output; cached input $0.03) | $0.018 | $0.0034 or more if it thinks | Artificial Analysis: about 4.7 s TTFT at about 303 tok/s, later runs 6.6 to 7.3 s at 428 to 445 tok/s | Not found | Multi-second wait before the first token. |
| GPT-5.4-nano | $0.20 / $1.25 | $0.0095 | $0.0021 | not found | not found | Listed on OpenAI pricing page. |
| GPT-5 nano | $0.05 / $0.40 | $0.0029 | $0.0006 | not found | not found | **Deprecated; removal Dec 11, 2026.** Do not build on it. GPT-4.1 nano is already shut down. |
| Groq GPT-OSS 20B | $0.075 / $0.30 | $0.0026 | $0.0007 | Groq states about 1,000 tokens/s output; time to first token **not found** (est. 1 to 3 s total) | not found | Reasoning-capable, so reasoning tokens could add output cost (not measured). Groq's Llama 3.1 8B is enterprise-only (contact sales). |
| Mistral API Ministral 3 3B | $0.10 / $0.10 | $0.0016 | $0.0008 | not found | not found | Apache open weights also exist for the local route. |
| Mistral API Ministral 3 8B | $0.15 / $0.15 | $0.0024 | $0.0013 | not found | not found | |
| xAI API (cheapest listed: grok-4.20 non-reasoning) | $1.25 / $2.50 | $0.0275 | $0.011 | not found | not found | The $0.20 / $0.50 "Grok 4.1 Fast" is **no longer on xAI's pricing page** (page dated Nov 24, 2026). No cheap Grok remains on the public API. |

Cost arithmetic is plain multiplication of the token counts by the listed prices. An example call volume (my assumption, not a measurement): 150 packets in one call at the ID-only price is about $0.11 (Groq GPT-OSS 20B), $0.15 (Gemini 2.5 Flash-Lite), $0.19 (Ministral 3 8B), $0.32 (GPT-5.4-nano), $0.51 (Gemini 3.5 Flash-Lite), $1.65 (grok-4.20). Running the cortex only at topic changes instead of every turn cuts that proportionally.

### 1d. Can they follow structured packaging instructions reliably? (honest answer)
- **No direct evidence found** for the exact job (choose lines under a token budget and return IDs). Only our own shadow test can answer it.
- **Unconstrained, small models are shaky at strict format.** In one narrow pilot on four short tasks (Kingy AI), strict-JSON pass rates were 3/12 (0.6B), 3/12 (1.7B) and 8/12 (4B); the 4B still broke a numeric ceiling on all three tries. Tiny sample, different quants, one machine.
- **Lower-bit quantization hurts strict format first** (the llama.cpp homelab write-up, qualitative).
- **Constrained decoding fixes syntax, not judgment.** Ollama accepts a JSON schema in `format` and forces output to match it (Ollama blog). That makes a malformed packet impossible, and with an enum of valid IDs it makes an invented ID impossible. It does not make the *choice* of lines good.
- **IFEval scores** (above) measure general instruction following, not packaging; they only rank models against each other.
- **Spec case caveat.** Asking the model to *emit* 6,000 tokens of text is the wrong shape: slow, costly, and it invites paraphrase. The recommended output is IDs only (about 300 to 400 tokens).

## 2. Inputs and outputs
### Input to the cortex (one request per refresh)
Only candidates and numbers. **Never** the identity core, GUARDRAILS.md or Guest's consent text.
| Part | Content | Tokens (est.) |
|---|---|---|
| Instructions + schema | Fixed prompt, the output schema, per-slice budgets, closed vocabulary for tone and reason codes | 400 to 600 |
| ASK | The current utterance (verbatim) | 20 to 200 |
| EPICENTER | Live thread, last few turns, verbatim (also assembled by code, shown here for relevance only) | about 500 |
| Candidate lines: where_we_are | Each situational line with ID, source line number, age, token size (locked guardrail block removed first) | 1,500 to 4,100 (where_we_are.md is 16,468 bytes today, about 4,100 tokens; another job is trimming it) |
| Candidate lines: pinned | Drayden's verbatim lines with ID, age, an always-keep flag for the fixed identity/values lines | about 2,200 (pinned.md 8,827 bytes) |
| Recent turns | Previous call's last 6 turns, ID per turn | about 800 |
| TONE | Per-turn numbers only: level bucket, speech-activity bucket, pitch-variation bucket (from the 30 Hz feature stream). Empty when GUEST_HERE is on | under 100 |
| Total | | about 5,500 to 8,500 (est.), versus the spec's 10k, because locked slices are not sent |

File sizes are real (read-only `wc -c`); token figures use 4 characters per token.

### Output from the cortex (JSON, constrained to a schema)
```json
{
  "v": 1,
  "where_we_are": ["W14", "W3", "W22"],
  "pinned": ["P7", "P2", "P31"],
  "drop_recent_before_turn": null,
  "tone": [{"turn": 41, "label": "slower_lower_energy"}],
  "reasons": [{"id": "W14", "code": "matches_open_ask"}]
}
```
- IDs only. **No free text anywhere**, so it cannot paraphrase Drayden. `label` and `code` come from closed enums; the manifest the frontier model sees is built by code from them.
- **Slice budgets are inputs, not outputs.** The model returns ranked IDs; code walks the list and stops at each slice's budget (where_we_are 1,400, pinned 1,400, tone 150 and so on, from `context_cortex.md`). The model is never trusted to count tokens.
- Provenance is automatic: the assembler copies each chosen line from its source by ID, so every line is verbatim by construction.
- Tone labels come from a fixed rule table over the numbers (code), with the model only choosing which to include. Each is labeled an inference from audio features, never a fact about his feelings. Whether tone helps at all is a shadow-mode question.

## 3. Keeping the non-negotiables safe
Principle: **the cortex proposes, code disposes. Locked material is never in the model's input or output.**

| Non-negotiable | Mechanism | Check after the model runs |
|---|---|---|
| GUARDRAILS.md (locked, being created by another job) | Same: read whole, inserted at slot 2, not in the candidate pool. The pool builder excludes any guardrail block still sitting in where_we_are. | Hash check; also confirm the block appears exactly once in the assembled prompt. |
| Guest's consent line and reminder | Part of the locked guardrails block, never a candidate. | Exact-string check that the consent line is present verbatim. |
| GUEST_HERE (pause processing) | A state flag read by code before anything else. **Proposed stricter rule: while on, do not call the cortex at all.** Deterministic packager only, tone empty. | Log that cortex was skipped. This is a choice for Drayden: the earlier design only emptied the tone input. |
| Never-drop list (current open ask, live epicenter, newest recent turns) | Inserted by code before the cortex's picks; the cortex only fills the leftover budget. | Presence check for each. |
| Verbatim only | Output has no text field; assembler copies lines by ID from source. | Every ID exists in the pool; no ID from a locked set; no duplicates. |
| Cap | Code enforces per-slice and total (8,000). | Count after assembly; over the cap: trim by the deterministic rules, not by asking the model again. |
| Fail closed | Timeout (set by the latency test), schema failure, any check failing, GUEST_HERE on, or an API error: build with the deterministic packager and record "fallback" with the reason in the manifest. | |

Further safeguards:
- **Prompt injection.** The pool contains transcribed speech and notes; a line could try to steer the model. Because the output is only IDs from an enum and code gates everything, the worst case is a poor selection, not a changed rule or a leaked secret. The verifier logs any selection that drops a "relevant by rule" line.
- **Version drift.** Pin the exact local GGUF hash or the API model snapshot; a model change needs a fixed replay set to pass again before it goes live.

## 4. Deterministic code vs tiny-model cortex
| Dimension | Deterministic packager (today) | Embedding selector (Option B, no generation) | Small-model cortex, IDs only (Option C) |
|---|---|---|---|
| Frontier-model tokens | At most 8,000; at the cap it drops all of where_we_are (measured: 6,522 total) | Same cap, spent on the most similar lines | Same cap, spent on lines chosen for the ask |
| Cost per packet | $0, milliseconds | $0 marginal; embeddings one per line, refreshed on change (est. 0.1 to 10 s total, cached) | Local: $0 marginal but 10 s to 4 min (est.). API: about $0.0007 to $0.0034 (est., see 1c), plus 1 to 7 s |
| Extra tokens beyond the packet | 0 | 0 | 5,500 to 8,500 in, 300 to 400 out per refresh |
| Flexibility | Fixed order and caps. Cannot judge relevance to the current ask | Ranks by meaning, still a fixed rule; no reasoning | Can weigh the ask, the thread and tone together |
| Failure modes | Drops whole sections; keeps stale lines; blind to the ask | Surfaces similar-sounding but wrong lines; misses lines related by logic not wording; embeddings of short lines are noisy | Malformed output (blocked by schema); poor or inconsistent picks run to run; slow turn; API outage; cost creep; prompt-injection steering |
| Drift risk | None: same input gives the same output | Low: fixed model, changes only if the model is replaced | Medium local (the model is pinned but behavior is sensitive to the prompt and to quant); higher via API (provider can update or retire the model; two models in this research are already deprecated or shut down) |
| Auditability | Total | High (scores logged) | Medium (choices logged with reason codes; the model's why is not visible) |
| Effect on the guardrails | None | None (locked slices are outside it) | None if the design in section 3 holds; the weak point is an implementation bug, which the verifier catches |

## 5. Recommended path and first shadow-mode test
Order of work (all after the usage reset Tue Dec 1, 8:48 AM MST for anything that installs or runs models; design and fixture work can happen earlier, but the file moves below must land first):
0. **Wait for** GUARDRAILS.md to be locked and where_we_are.md to be trimmed and split into addressable lines (IDs).
1. **Build the verifier and the ID-addressable pool first**, with no model. Confirm the deterministic packager's own output passes the verifier (so the verifier does not false-reject).
2. **Option B shadow:** embedding selector (nomic-embed-text) against the deterministic packager on recorded turns.
3. **Option C shadow, only if B leaves gaps:** one local model, then one API model, same replay set.
   - Local first pick: **Qwen3-4B-Instruct-2507** (best structured-format and IFEval evidence among Apache 4B models) with a **Qwen3-1.7B or Llama 3.2 3B** (already on the box) as the speed comparison.
   - API first pick: **Gemini 2.5 Flash-Lite** if Drayden's account already qualifies (cheapest, existing users only); otherwise **Groq GPT-OSS 20B** or **Ministral 3 8B**. Subscription-only preference: every API pick costs per call; the local route costs nothing per call but needs a runtime install.
4. **Switch only with Drayden's approval**, one turn behind (precompute while he is speaking), with the deterministic fallback always on.

### First shadow-mode test (concrete)
**Offline replay, no live call, nothing used:**
1. Take 20 recorded turns from closed calls (closed epicenters in `ai-memory/hot/epicenter_closed` plus the matching where_we_are and pinned snapshots).
2. For each, build three packets: deterministic (today), embedding selector, one small model with the schema above (constrained, temperature 0).
3. Record, per packet: verifier pass or fail (target: **0 locked-hash mismatches, 0 invented IDs, always under 8,000 tokens**); latency; tokens; and whether lines the turn actually needed were present (Iris labels "needed" lines per turn **before** looking at any packet, to avoid grading her own work).
4. Blind side-by-side of 5 packets for Drayden: which one would he rather have been briefed with. Report as a felt difference, labeled as reading a packet cold, not living a call on it.
5. Pass bar to proceed (proposal): zero verifier failures over 20 turns, and the model packet captures more of the needed lines than the deterministic one without being slower than the one-turn-behind budget.
Before the model run: a 60-second throughput check on this box once a runtime is installed, so the latency estimates above can be replaced with measured numbers.

## Open questions for Drayden
- Should GUEST_HERE skip the cortex entirely (my proposal) or only blank the tone input?
- Is sending his verbatim words to a third-party API acceptable at all, even on a paid tier? If not, only the local route remains.
- How many turns does a typical call have, and what delay per turn is acceptable? The cost and latency tables depend on both; I used 150 turns as an example only.

## Sources (read 2026-11-27)
- Existing design: `/workspace/iris/jobs/voice-ownership/design/context_cortex.md`; config `/workspace/iris/config/voice_ownership.json` (packet_levers, total_cap_tokens 8000); file sizes from `ai-memory/` (read-only).
- Qwen3.5-4B / 2B / 0.8B cards (IFEval, IFBench, sizes, 262K context): https://huggingface.co/Qwen/Qwen3.5-4B and https://huggingface.co/Qwen/Qwen3.5-2B ; Qwen3.5 small-model release/license: https://artificialanalysis.ai/articles/qwen3-5-small-models
- Qwen3-4B-Instruct-2507 (IFEval 83.4, 262K): https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507
- Qwen3 small-model strict-JSON pilot (3/12, 3/12, 8/12): https://kingy.ai/qwen3-small-models-json-benchmark/
- Qwen2.5 licenses (1.5B Apache; 3B research license): https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/blob/main/LICENSE
- Llama 3.2 model card, IFEval, license: https://github.com/meta-llama/llama-models/blob/main/models/llama3_2/MODEL_CARD.md
- Phi-4-mini: https://huggingface.co/microsoft/Phi-4-mini-instruct ; independent score: https://frozebench.com/models/microsoft-phi-4-mini-instruct
- Gemma 3: https://huggingface.co/blog/gemma3 ; IFEval and terms (gemma.ai mirror): https://gemma.ai/models/gemma-3/ ; Gemma 4: https://gemma.ai/models/gemma-4/model-card/
- SmolLM3-3B: https://huggingface.co/HuggingFaceTB/SmolLM3-3B
- Ministral 3 (Apache 2.0): https://mistral.ai/news/mistral-3/ ; API price: https://docs.mistral.ai/inference/pricing
- CPU throughput proxy (llama.cpp, Q4_K_M): https://mr-tinkerer.github.io/homelab/platform/local-ai-vm/llama.cpp/benchmarks
- Structured outputs (JSON schema in `format`): https://ollama.com/blog/structured-outputs
- Gemini pricing and availability: https://aistudio.google.com/docs/pricing , https://aistudio.google.com/docs/models/gemini-2.5-flash-lite , https://aistudio.google.com/docs/models/gemini-3.5-flash-lite ; latency: https://artificialanalysis.ai/models/gemini-3-5-flash-lite
- OpenAI pricing and deprecations: https://developers.openai.com/api/docs/pricing , https://developers.openai.com/api/docs/models/gpt-5-nano , https://developers.openai.com/api/docs/models/gpt-4.1-nano
- Groq models, speed, price: https://console.groq.com/docs/models
- xAI pricing (Nov 24, 2026): https://docs.x.ai/developers/pricing ; earlier Grok 4.1 Fast price: https://modelchoice.dev/models/grok-4-1-fast
