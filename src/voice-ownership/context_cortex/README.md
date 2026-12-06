# Context Cortex (shadow mode)
Directed by Drayden, Friday, November 27, 2026, 11:45 PM MST, call 36357d6c: "Start the context cortex in shadow mode using a small language model from the beginning." Built the same night on Iris's own computer (the box). Nothing on the PC. No external model API was called.

**Status: SHADOW ONLY.** `cortex_config.json` has `shadow_enabled_live: false` and `use_for_live_packets: false`. The live packet still comes only from `context_packager` (its code and `config/voice_ownership.json` were not changed). Nothing goes live until Drayden reviews the shadow logs.

## What it does
A small local model (Qwen3-4B-Instruct-2507, Q4_K_M, llama.cpp on CPU) reads numbered candidate lines and returns, as schema-constrained JSON, the IDs it wants in the per-turn part of the packet, most important first, plus up to six compressions of long non-Drayden notes and one tone phrase. Code does everything that must be exact.

| Step | Who | Rule |
|---|---|---|
| Drayden's words | code | Any pinned line, any line by speaker Drayden, and any line with a quoted span is marked (D): verbatim only. The schema does not even offer (D) lines for compression; if a compression for one arrived anyway it is discarded and flagged. Code inserts the original text by ID. |
| Selection and order | model | `order`: up to 40 IDs. `compress`: up to 6 `{id, text}` for long non-(D) lines, max 220 chars. `tone`: one short phrase. Grammar-constrained (JSON schema with ID enums), temperature 0. |
| Compression check | code | Numbers, capitalised names and negations in the source must survive in the compression; if not, the verbatim line is used and the event is flagged. |
| Budgets and cap | code | Newest epicenter lines first (never dropped, 600-token budget), then the model's order within slice budgets (where_we_are 1,400, pinned 2,300, recent 1,000) and the total cap from `packet_levers.total_cap_tokens` (8,000). |
| Locked slices | code | Identity core (as packaged by the live lever path) and GUARDRAILS.md are inserted from disk, never sent to the model, and verified after assembly: sha256 of each block, guardrails bytes present, Guest's consent line present byte for byte. |
| Verifier and fallback | code | Unknown ID, hash mismatch, locked text in the prompt, over cap, malformed JSON, timeout, server down, GUEST_HERE on: the cortex packet is rejected and the deterministic packet stands; the reason is logged. |
| GUEST_HERE | code | If `config/thinking_box.json` guest_here is true (or the GUEST_HERE flag file exists), the cortex is skipped entirely and tone is blank. |

## Files
- `cortex.py`: pool, prompt, model call, assembly, verifier, `shadow_build()`.
- `cortex_config.json`: shadow flags (OFF for live), model file, server port, threads, timeout, budgets.
- `replay_prep.py`, `replay.py`: offline replay from closed calls; logs in `shadow_logs/`.
- `run_low.sh`: runs the server at nice 19, idle IO, ~11.4 GiB virtual-memory cap (about 4 GiB resident).
- `audio_guard.py`: while the shadow job runs, polls `alerts/status.json` every 2 s and kills the model server if an audio RED is active.
- `runtime/llama-b12823/`: llama.cpp prebuilt CPU binaries (b12823). `models/`: the GGUF.
- `tests/test_cortex.py`: verifier and locked-slice bypass tests (no model).

## Run
```
cd /workspace/iris/jobs/voice-ownership && python3 -m unittest -v context_cortex.tests.test_cortex
# server (low priority, 2 threads):
context_cortex/run_low.sh context_cortex/runtime/llama-b12823/llama-server -m context_cortex/models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf -t 2 -c 12288 --port 18931 -np 1
python3 context_cortex/replay.py shadow_run
```

## Qwen close-out shadow test (2026-11-28, 9:16 PM MST, call 77659293)

Wraps the existing after-processor (Qwen3-4B, 12-pick cap, reason codes, `require_recent`) so it receives the same sources that `context_packager.build_packet` uses, built from a closed call's real turns. It runs beside the code packet; per-turn IDs, reason codes, latency, and a valid/fallback flag are logged to `shadow_logs/qwen_closeout/turns.jsonl`, with a short per-call overlap summary in `shadow_logs/qwen_closeout/summaries/`. Truncated model JSON (the earlier 300-token cap crash) is salvaged when possible, otherwise the turn is a logged fallback.

`shadow_enabled_live` and `use_for_live_packets` stay false. This does not edit `core/closeout.py`. A waiter (`qwen_closeout_shadow.py`, box-keepalive target `qwen_closeout_shadow`) watches `last_call_closed.json` and new SUMMARIES headings, and also accepts `enqueue_closed_call(call_id)` so a later close-out worker can hook it. Qwen starts only when no call is live and audio is not RED, at nice 19 with 2 threads. Stop file: `shadow_logs/qwen_closeout/QWEN_SHADOW_STOP` (never removed by keepalive).

## Between-call role: evaluate-and-adjust (2026-11-28 about 11:05 PM MST, Drayden, live call 77659293)
The close-out waiter no longer replays line-picking. `cortex_config.json` sets `between_call_role` to `"evaluate_adjust"`. After each call closes, Qwen reviews that call's packages and proposes assembler rule changes. The changes are gated by allowlist, bounds and mechanical checks, then adopted at the next call through `live_cortex/adjustments/active_rules.json`. See `live_cortex/EVALADJ_README.md`. The line-picking `SYSTEM` prompt in `cortex.py` is kept but unused, and `between_call_role: "line_picking"` restores it. No model-verification tests are run.
