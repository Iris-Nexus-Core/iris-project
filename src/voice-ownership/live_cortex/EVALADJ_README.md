# Context cortex: between-call evaluate-and-adjust loop

Built 2026-11-28 about 11:05 PM MST (Drayden, live call 77659293, request 10:54 PM MST). This replaces the Qwen close-out waiter's line-picking job.

## The loop
1. **During a call:** the live assembler builds one context package per voice turn: shadow packager, fast lane, levers, importance tags, and hot cache. Transport stays `mock`, and the live flags stay false.
2. **After the call closes:** the waiter (`context_cortex/qwen_closeout_shadow.py`, with `cortex_config.json` `between_call_role: "evaluate_adjust"`) calls `live_cortex/evaladj.py process_call`.
   - Code gathers that call's inputs: packets from `logs/shadow_pipeline/shadow_turns.jsonl` and `packets/`, Drayden's raw ASR turns, and his relayed asks (rolling-follower turns file).
   - Code also gathers the assembler's actual rule values.
   - Local Qwen3-4B judges whether the packages served what he asked and proposes rule changes, with at most 4 proposals.
   - There is no line-picking and no scoring against labels.
3. **Gate:** see below. Everything is logged append-only in `adjustments/`:
   - `proposals.jsonl` holds every proposal.
   - `applied.jsonl` holds applied changes and rollbacks.
   - `needs_review.jsonl` holds changes that were not applied.
   - `runs.jsonl` holds one record per close-out.
4. **Next call:** readers take `adjustments/active_rules.json` at call open. Every version is kept in `adjustments/versions/active_rules.vNNNN.json`.
   - `levers.active_levers()` (v2 caps)
   - `shadow_pipeline/fast_lane.py` (`_knob`)
   - `hot_cache/hot_cache.py` (`RETURN_BUDGET_BYTES`)
   - `core/importance.py` (weights and extra phrases)

## Gate (auto-apply: `cortex_config.json` `evaladj_auto_apply`, currently true)
A proposal is applied only if it passes every check:
- The JSON is valid.
- The key is in `active_rules.ALLOWLIST` and is not marked review-only.
- The integer is inside its bounds and within 50% of the current value. A phrase must be plain lowercase, 3 to 40 characters, and contain no locked word.
- It cites real evidence IDs.
- Confidence is at least 0.5.
- No more than 3 have been applied this close-out.
- No call is live and audio is not RED.
- The candidate file parses and reads back.
- The packet still builds within 8,000 tokens with guardrails present.
- Importance and fast-lane smoke checks pass.
- With the candidate in place, these suites pass: `test_levers`, `test_shadow_pipeline`, `test_voice_ownership`, `test_guardrails_loadtime`, `test_hot_cache` and `test_epicenter`.

The active file is backed up first, as `active_rules.json.backup-YYYYMMDD-HHMM-pre-qwen-adj-<id>`. Anything else goes to `needs_review.jsonl` and is not applied. Readers re-check bounds at read time, so a value that is out of bounds falls back to the code default.

Review-only knobs are set by Drayden or are code constants. Qwen sees them and may propose changes, but they are never auto-applied:
- `total_cap_tokens` 8000
- hc 7-day window
- timeline 60 KB
- epicenter 10 exchanges
- v2 section order

Identity, guardrails, consent and core files are never in the prompt or the rule set.

## Commands
- `python3 live_cortex/evaladj.py rules` shows the rule text Qwen sees.
- `python3 live_cortex/evaladj.py prompt CALL` shows the exact prompt, without running the model.
- `python3 live_cortex/evaladj.py dry-run CALL --mock` runs the full pipeline into a temp directory. Use it without `--mock` for the real model; it refuses during a live call or RED.
- `python3 live_cortex/evaladj.py rollback` restores the previous active-rules version as a new version. It is refused during a live call; use `--force` only between calls.
- `python3 live_cortex/evaladj.py status`
- To turn auto-apply off, set `cortex_config.json` `evaladj_auto_apply` to false. Every proposal then goes to review.
- To go back to the old job, set `between_call_role` to `"line_picking"`. The selector prompt is still in `cortex.py`.

## Adoption timing (honest limits)
- **The hc budget:** taken by each fresh `hc` process.
- **v2 lever caps:** `active_levers()` re-reads them on every build, and the watcher reloads `levers.py` when it changes.
- **Importance:** new processes pick it up, and the fast lane does when `hot_cache.py` reloads.
- **Fast-lane caps:** the shadow watcher (pid 60584) imported `fast_lane` before this change, so it uses the new knobs only after it restarts. It also needs a restart to use the v2 profile.
- **Epicenter daemon (pid 266346):** it loaded `importance.py` at start, so it sees overlay weights and phrases only after its next restart.
