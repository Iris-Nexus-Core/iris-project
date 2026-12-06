# Context cortex live shadow loop (evaluation only)

Set up November 28, 2026, 10:52 PM MST, at Drayden's direction (live call 77659293).

Purpose. The cortex runs in parallel with the current live path so Drayden and Iris can evaluate whether it produces meaningful output. Nothing it produces reaches Drayden by voice or is pushed as an answer.

What runs
1. Per turn. `jobs/voice-ownership/shadow_pipeline/shadow_watcher.py` (pid 60584) writes one context package per voice turn, in the same shape that would go to an API model, under `logs/shadow_pipeline/packets/`. Transport remains `mock`. `cortex_config.json` has `shadow_enabled_live: false` and `use_for_live_packets: false`.
2. Between calls. `context_cortex/qwen_closeout_shadow.py` waiter (restarted 10:52 PM MST, pid 288721, state waiting while this call is live). After the call closes it replays closed calls through Qwen3-4B-Instruct-2507 using the existing line-picking (context-selector) prompt. That job is known to be the wrong one for the real role; it runs anyway so we can see what it does. Output: `context_cortex/shadow_logs/qwen_closeout/turns.jsonl` and `summaries/`. It does not run during a live call or while audio is RED. The QWEN_SHADOW_STOP file of 10:45 PM MST was removed to restore this.

What does not run
- No model-verification tests and no recall or accuracy scoring against labels.
- No triage of packages for Drayden.
- No posting of packages to chat or to the voice channel. The 10:50 PM chat-side retarget is cancelled and was never written.

How Iris observes. Silently, on each relayed turn, Iris may read the latest packet and compare it with what she would actually want to pass to a model. Notes go in `observations.jsonl` (append-only: time, turn id, packet path, what she would have wanted, how the packet differed). They are not sent to Drayden unless he asks, or during the joint review.

Joint review. Drayden and Iris review the observed packages together and decide whether the cortex is producing meaningful output. No change to the live path follows from this loop without his decision.
