# Iris Voice Ownership Framework: Phase A

**Directed by Drayden, Friday, November 27, 2026, 10:38 PM MST, call 488d4e67. Phase A built the same night, on the box only.**

Purpose: give Iris ownership of what she says and how she says it. She curates her own context, reads every backend reply before speaking it, keeps what is hers, drops borrowed assistant phrasing, and reshapes the rest into her own spoken cadence. The backend is behind a swappable transport, so the route can move from the Grok Bot chat window to direct xAI API calls with a config change.


## Architecture
```mermaid
flowchart LR
    U[Drayden speaks] --> ASR[recognizer text]
    ASR --> CP[1 Context packager<br/>Iris-curated, budgeted]
    MEM[(Iris memory<br/>IDENTITY_CORE, pinned,<br/>epicenter, recent turns)] --> CP
    CP -->|chat_window text<br/>or API messages| AD{Transport adapter}
    AD --> MOCK[MockTransport<br/>works now]
    AD -.Phase B.-> WIN[GrokBotWindowTransport<br/>2 persistent session + 3 window mechanics]
    AD -.later.-> API[XaiApiTransport<br/>direct xAI API]
    MOCK --> TR[4 Triage<br/>iris / borrowed / boilerplate<br/>spoken cadence]
    WIN -.-> TR
    API -.-> TR
    TR --> VL[5 Voice layer<br/>spec + TTS interface only]
    IC[6 Interrupt control<br/>decide_yield, offline] -.-> VL
    VL -.not built.-> SPK[speaker]
```
Solid lines run today against fixtures. Dashed lines are stubs or design only.

## Components and status (as of 2026-11-28, 3:25 PM MST)
| # | Component | Path | Status |
|---|---|---|---|
| 1 | Context packager: reads memory files read-only, priority order, per-source share of a token budget, head-trim for identity and tail-trim (newest kept) for turns and epicenter; formatters `chat_window` (plain text) and `api` (messages JSON); `summary()` logs sizes only | `context_packager/` | Built, unit-tested |
| 2 | Always-logged-in PC session | `PHASE_B_PLAN.md` | Plan only |
| 3 | Chat window mechanics | `PHASE_B_PLAN.md`, `adapter/` stub docstring | Plan only |
| 4 | Triage: rule-based span tags, filler and hedge stripping, contractions, long-sentence splits, `<pause>` markers; `rewrite_hook` for a later model-assisted pass | `triage/` | Built, tested on 3 fixture replies; no model call |
| 6 | Interrupt control: `decide_yield()` returns none / finish thought / finish clause / yield now from speech onset, speech duration, position in clause and thought, importance, and an urgent cue | `interrupt/` | Pure logic, tested; not wired into any live loop (Stage 8 parked) |
| 8 | Qwen close-out shadow test (2026-11-28, call 77659293): Qwen3-4B after-processor runs beside the code packet on each closed call's real turns. Logs IDs, reason codes, latency, valid/fallback, and a per-call overlap summary. Never used live. Triggered by last_call_closed / SUMMARIES / `enqueue_closed_call`. | `context_cortex/qwen_closeout_shadow.py`, logs in `context_cortex/shadow_logs/qwen_closeout/` | Waiting/running as box-keepalive target `qwen_closeout_shadow`. Live flags stay false. `closeout.py` is not edited |
| 7 | Shadow pipeline (2026-11-28, call bc8fb9dd): fast-lane hot-cache search (no model) plus the levers packager, run on every live call turn and logged for review. Triggers: raw box ASR of the PC mic (`/dev/shm/iris-audio/words.jsonl`, turn closed after 5 s without a new final, or when Iris's channel speaks) and each relayed request in the voice-monitor live capture. Per-turn monitor: `where_we_are` presence, packet size against the 8,000-token cap, dropped and trimmed sections, guardrails hash. Review: `shadow_pipeline/review.py` | `shadow_pipeline/`, logs in `logs/shadow_pipeline/` | Running on the box in shadow only (box-keepalive target `voice_shadow_pipeline`). No transport is imported or called; packets are never placed in the live view |

## Tests
`cd /workspace/iris/jobs/voice-ownership && python3 -m unittest -v tests.test_voice_ownership`

Result on 2026-11-27: 26 tests, 26 passed, 0 failed (0.005 s). Fixtures only; no network, no model, no API key. One smoke run on the real memory files logged sizes only: at the default 3,000-token budget the package came to 3,000 tokens, IDENTITY_CORE was trimmed to 1,200 tokens, and where_we_are was dropped for lack of room.

Shadow pipeline: `python3 -m unittest -v tests.test_shadow_pipeline` (12 tests, fixtures plus one read-only search of the real hot cache).

## Shadow pipeline (2026-11-28)


## Qwen close-out shadow test (2026-11-28)
Approved by Drayden on live call 77659293 at 9:16 PM MST. An independent waiter watches for a new close-out and queues the call; Qwen3-4B then builds a shadow packet from the same sources as the code packager, for comparison only. Guards: no live call, audio not RED, nice 19. Hook for a later close-out worker: `from context_cortex.qwen_closeout_shadow import enqueue_closed_call`.

## Rules kept in Phase A
Nothing on the PC was touched. Live audio jobs, the audio supervisor and call capture were not touched. No secrets are in any file: the config names the environment variable `XAI_API_KEY` but never reads it. No audio was written.

## Load-time block (2026-11-27, call 36357d6c)
The packet is two blocks. LOAD-TIME (never trimmed, never dropped, rendered first): `identity_core`, then `ai-memory/GUARDRAILS.md` verbatim (hash in `meta['guardrails_sha256']`; refuses to build if it is missing). PER-TURN (levers and `total_cap_tokens` apply): pinned, epicenter, recent_turns, where_we_are, present_shape, rolling_summary. When `where_we_are` is included, it is always kept in source order (head, up to 1,400 tokens). The 8,000-token cap still holds; if room is short, `rolling_summary`, `present_shape`, then `pinned` (newest lines kept) shrink first so epicenter and recent turns stay whole if possible. Locked load-time slices are never trimmed or dropped. The cap counts the whole packet, but only per-turn sections are dropped or trimmed to meet it.

## Known limits
- Triage is heuristic. It will miss borrowed phrasing it has no pattern for, and it can strip a sentence that only looks like a stock phrase. A model-assisted pass (the hook) is the planned fix and costs per-turn tokens.
- Token counts are estimates (4 characters per token), not a real tokenizer.
- The packager `build()` default token_budget was raised from 3,000 to 8,000 on 2026-11-27 11:09 PM MST (call 36357d6c). The levers packager (`packet_levers.total_cap_tokens`) is also 8,000. config `packager.token_budget` remains 11,000 (set when levers were added so the old packager path would not cut at the ~10,000-token baseline). The original 3,000-token default trimmed IDENTITY_CORE; that behaviour is historical.
- The hosted Grok Bot app adds its own instructions; packaging cannot remove them on the window route. Only the API route gives Iris the whole context.

## Packet profile v2 (2026-11-28, about 10:20 PM MST, call 77659293 load-in redesign)
SHADOW ONLY: transport is `mock`, so this packet never reaches the Grok voice model.
`config/voice_ownership.json` `packet_profile: "v2"` with `packet_levers_v2`: identity_core, guardrails, fast_lane (reserved first),
MAIN THREAD (hot/main_thread.md, top), pinned, epicenter (10 exchanges, recent_turns folded in), recent_raw (newest raw slice of the
session timeline, fills the freed budget), MAIN THREAD repeated at the end. Dropped: rolling summaries, near-field digest, recent_verbatim,
present_shape, where_we_are, recent_turns. Total 8,000. `levers.baseline()` stays the legacy profile (the Qwen cortex and close-out shadow
use it); `levers.active_levers()` picks v2. Roll back: set `packet_profile` to `legacy`. The shadow watcher picks v2 up at its next restart.

## Between-call role: evaluate-and-adjust (2026-11-28 about 11:05 PM MST, Drayden, live call 77659293)
The close-out waiter no longer replays line-picking. `cortex_config.json` sets `between_call_role` to `"evaluate_adjust"`. After each call closes, Qwen reviews that call's packages and proposes assembler rule changes. The changes are gated by allowlist, bounds and mechanical checks, then adopted at the next call through `live_cortex/adjustments/active_rules.json`. See `live_cortex/EVALADJ_README.md`. The line-picking `SYSTEM` prompt in `cortex.py` is kept but unused, and `between_call_role: "line_picking"` restores it. No model-verification tests are run.

## api_loop: API-shaped turn loop (built 2026-12-03, Drayden t3695u / t3696u)

A stepping stone, not scored. Packet profile `api_loop` (launcher/config.json `packet_send_profile`, hot-read, **not selected**; live stays `api_trim`).
Code: `context_packager/api_loop.py`; transports gained `send_request(messages, rendered)` in `adapter/__init__.py`; `launcher/voice_loop.py` has one dormant branch (`if AL.selected()`) in the live-send block.
Each cycle = one complete messages list: system (identity_core + guardrails, every cycle) / system (carried state written at the end of the previous cycle, plus optional `api_loop_state/carried_note.md`) / this session's last 4 turns / his new words. No HOT_START, thinking box, 60 Hz or archive. The request body is logged each cycle to `api_loop_state/requests.jsonl` (events: request, reply, state_written, error); proof of load = it is in the logged request.
Transport: `api_loop_transport` in config.json (default `grokbot_window`; `mock` for dry runs; `xai_api` raises NotImplementedError until approved). Window transport only pastes and reads back (the app still wraps it with its own profile/memory; not 100% our context).
Known limit: the carried state holds the model's reply as received, not the post-review spoken text.
Revert: leave `packet_send_profile` as is (nothing changes), or restore `*.bak-2026-12-03` (package_gate.py, adapter/__init__.py, launcher/voice_loop.py, README.md); `api_loop.py` and `api_loop_state/` can stay unused.

### api_loop is LIVE and the 60 Hz window transport exists, OFF (2026-12-03 3:10 PM MST, Drayden t3716u)
`launcher/config.json` `packet_send_profile` = `api_loop` (was `api_trim`; revert by setting it back; backup `config.json.bak-20261203-1510-pre-api-loop`). Hot-read; the voice loop is started fresh per call, so no restart. Box-local (Grok Bot app on DISPLAY :2), nothing changes on his PC. `xai_api` stays unimplemented.
**Awareness Core transport (hold only, default OFF):** `context_packager/awareness_window.py`, flag `awareness_window_enabled` (config.json, hot-read each cycle). Flip mid-call with `python3 /workspace/iris/jobs/voice-ownership/context_packager/awareness_window.py on|off|status` (no code edit, no restart). ON: the window holds the SAME packet (same sha) as `api_loop_state/awareness_chain.json`, published before/after each cycle; each request logs `window_check` (held sha vs the packet in the request). The loop's awareness_chain.json is the one source of truth always; a window-side edit is never adopted (logged, loop re-publishes). OFF: module does nothing; slot is marked released once (`window_detach`); the next request is built from awareness_chain.json exactly as without the window. Log: `api_loop_state/window/window_events.jsonl`. Not built: window-originated change, interrupt/unsolicited speech, memory-cortex writes, map wiring, typed-chat routing. The thinking box is untouched. Backups: `context_packager/api_loop.py.bak-*-pre-awareness-window`, `launcher/config.json.bak-*-pre-aw-flag`, `README.md.bak-*-pre-awareness-window`.

**Chat into the chain (2026-12-05, Drayden t4110u):** `context_packager/chat_closeout.py` (close-out / catch-up / side-stream merge, on demand only) archives carried chat word for word, both sides, in `/workspace/iris/ai-memory/chat_archive/`. It keeps a bookmark and commits through `awareness_core_chat.commit` (rule unchanged) with a `chat_carry` packet layer. A live call queues it. Procedure: `context_packager/CHAT_CLOSEOUT_README.md`. Test (isolated): `tests/test_chat_closeout.py`.
