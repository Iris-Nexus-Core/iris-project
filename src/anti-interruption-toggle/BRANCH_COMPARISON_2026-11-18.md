Read-only. Prepared 2026-11-18 ~9:40 AM MST, with anti_interruption_scaffold.enabled = false.

## Main: jobs/base-agent-beta
- Capture inputs: none. Text turn loop only (loop.py ingest). No You/Bot audio streams, no sidecars.
- Self-view: model.py ModelBrain._conversation renders "User:" and "Agent:" lines from logs/turns.jsonl;
  coherence.recent_window 20 records, model.recent_lines 12, prompt_cap 16 KB (oldest lines dropped first, silently).
  Conduct.context_turns excludes only replies marked dropped by a cut-off (restate guard), not used for the prompt.
- Buffers: coherence window; replay buffer_seconds 120; memory capture_turns True, auto_reconstruct True.
- Flags: conduct.context_discipline_at_seam True; model/threads/tutor enabled False; job_budget enabled True
  (caps_pending_confirmation True); no perception flag; scaffold now off via master file.

## Iris harness
Identical to main (imported unchanged): _conversation, recent_window 20, recent_lines 12, prompt_cap 16 KB,
context_turns, replay buffer, context_discipline_at_seam True.
Iris-only additions:
- Two-way capture on the PC (box copy silence-threshold/src/capture_call_v3_2.py; mirror grokbot-call-capture/capture_call.py is older v2-era):
  You = Brio mic, Bot/Them = per-app process loopback; call-*.txt log, .turns.jsonl timing sidecar, -you/-bot audio,
  .holds.jsonl (v3.2 silence gate), hot_window via call_context.write_hot_window (100 KB of You+Bot lines).
- Rotating/continuity: post_interaction_capture.py last_turns (default 6, max 12, 3000 B), near_field_digest; voice profile line replays last 5-6 turns.
- ten_turn_iris.py IrisBrain: stable/rotating pack split; prior_recap not double-sent; dropped lines get a "Left out" recap note;
  flags pack="conversation", full_pack_only_on_first_decide False, omit_identity_on_work False. Work pack omits the rotating pack.
Scaffold off changes in this structure: silence gate (trim + .holds.jsonl) off in the box copy only; PC unchanged until synced.
Self-view intact: no code path strips Bot/Agent lines.
Perception-split WIP (separate task, files modified 9:34-9:38 AM MST): config/perception_split.json (enabled true),
perception/perception_flag.py, perception/perception.py, post_interaction_capture.py (drops You lines that are >=80% word
overlap with Bot speech within 40 s from last_turns/checkpoint), pending-pc/perception-split/near_field_digest.py (same, PC pending),
voice-agent voice/interface.py + inputs.py (echo-suspect turns routed to a perception channel and not answered).
Bot lines are never dropped by it. Risk: a real You line that quotes the agent closely is treated as echo.

- base/base_agent_beta is byte-identical to main except config.py job_budget caps_pending_confirmation False.
- Self-view, windows, caps: same as main.
- No capture: pilot_agent/perception.py is an inert NullPerceptionHook; gates.py perception_hook "unbuilt", default False.
- Flags differing from main: profile.py context_discipline_at_seam False; overlay anti_interruption_scaffold.enabled False,
  pinned by pilot_agent/scaffold.py (added by a parallel task 9:35 AM MST); model/threads/tutor forced off; voice_form_reading "text_cues".
