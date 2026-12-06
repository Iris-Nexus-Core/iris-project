# Efficiency update plan — 17 November 2026

Purpose: set out, for review and not for implementation in this job, how both the base model and the Iris configuration would apply the three efficiency strategies taken from today's usage analysis. The strategies sit in how calls are assembled: they are backbone structural work under both models, not a change to model weights and not a change to production files today.

This document is a draft. It was written on Tuesday, 17 November 2026, in America/Phoenix time (MST, UTC-7). Work was confined to `/workspace/opentrain/jobs/efficiency-update/`. No production or source file outside this folder was edited. Nothing was changed on Drayden's PC or OneDrive. No paid model call was made. No routine or scheduler was created.

## 1. Terms

- **Base model** means base-agent-beta at `/workspace/opentrain/jobs/base-agent-beta/`, package version `0.9.0-phase9` (`base_agent_beta/__init__.py`). Its brain assembles each model call in `ModelBrain.build_messages` (`base_agent_beta/model.py`).
- **Iris model**, in this job, means the Iris configuration harness at `/workspace/opentrain/jobs/iris-integration/`. That harness loads read-only copies of Iris's start files and prepends them as a first system message through `IrisBrain.build_messages` in `scripts/ten_turn_iris.py`. It is staging only. The iris-integration README states that nothing in that folder is wired into the live voice loop, IrisCall, the PC, voice-agent, close-out, HOT_START, the digest, MEMORY_BOOTSTRAP, or any core file.
- **Turn**, in the usage study, is an inferred grouping of billing events, not a field in the export. The rules are in `/workspace/usage-study/USAGE_STUDY_2026-11-17.md` section 3.4.
- **Strict conversation set** means the 63 inferred high-confidence conversational turns in that study (zero-nudge JSON calls, plus pre-first-nudge turns). It is the headline no-task set. It is not a ground-truth label.
- **Broad conversational set** means the 875 inferred conversational turns, including 812 low-confidence turns that may contain leaked background work. The study marks this as an upper bound, not a clean conversation figure.
- **Follow-through burst** means one of the 58 medium-confidence inferred task clusters: a non-call 90-second cluster that starts within 15 minutes after a nudged call ends, or that overlaps a recorded routine window. The study's published median for these 58 is about 1.35 million raw tokens and 16 events each.
- **Raw tokens** are the sum of cache-write, cached prompt, fresh prompt, completion, and reasoning text tokens. Official USD in the export is 0, so this plan measures cost in tokens, with optional effective-cost units under the study's assumed weights (cached prompt 0.10, fresh prompt 1.00, cache write 1.25, completion 5.00, reasoning 5.00). Those weights are an assumption, not xAI or Cursor prices.
- **Stable prefix** means the leading bytes of a prompt that should be identical from one decide step to the next in the same session, so a prompt cache can hit. Changing those bytes mid-session turns a cached prompt into a cache write plus fresh prompt.
- **Handoff packet** means a short, written brief for the next chunk of a job: what was done, what remains, pointers into the verified turn chain, memory identifiers, and verification status. It is the document a new session would start from, instead of the parent call's full history.

## 2. Why this plan exists, and what the study actually shows


Figures used here, taken from study sections 5, 6, 7 and 8 unless noted:

- All events together used 780,743,477 raw text tokens. Cached prompt tokens were 93.6% of that total. Grok Bot accounted for 99.8% of raw event tokens.
- The strict conversation set is 63 turns, 140 events, 15,607,564 raw tokens, which is 2.0% of all event tokens. Median raw tokens per turn: 165,839. Mean: 247,739. Median cached prompt: 147,968. Median fresh prompt: 3,997. Median completion: 1,340. Median events per turn: 2.0.
- All inferred task turns: 670 turns, median 217,376 raw tokens (about 1.31 times the strict conversation median). High-confidence nudge turns (612) have a median of 197,322 raw tokens, about 1.19 times the strict conversation median.
- The 58 follow-through or routine clusters hold 160,351,531 raw tokens, which is 20.5% of all event tokens, with a median of 1,352,238 raw tokens (about 8.15 times a strict conversation turn) and a median of 16 events each.
- The broad conversational set is 27.1% of all event tokens. The study calls this an upper bound because of possible contamination. Unknown turns are 30.6%.

A later, read-only count of the study's own `outputs/turns.csv`, recorded in the companion measurement plan, finds that 35 of those 58 follow-through clusters exceed 1,000,000 raw tokens and that those 35 hold 152,261,663 tokens, or 19.50% of all event tokens. Almost all of the 20.5% follow-through share therefore sits in bursts already above one million tokens.

The study's own reading, in section 7.2 and 8.2, is the reason for the three strategies: a typical conversation turn is only a couple of billing events and a modest completion, but it still carries a large cached prompt. Ordinary spoken task turns are only a little heavier, because both are dominated by the same re-sent context. The large share is the follow-through bout after a dispatch, not the spoken turn that launched it.

Strategy 3 must not be framed as "plain dialogue is only about 2%, so conversational context is waste." The 2% figure is the strict set only. That set is small (63 turns), tilted toward early-call and short zero-nudge calls, and likely understates a mid-conversation exchange on a long call, at least on cache volume (study section 7.2). Strategy 3 is about the context carried during work turns and follow-through bursts, where the same kind of cached prompt dominates and where most of the token mass sits.

Two further facts bound what this draft can change:

- The 166-thousand-token conversation median is a live Grok Bot figure. The base-agent-beta sandbox is much smaller. An offline probe run at 1:45:03 PM MST today, with the fake scripted model and no paid calls, measured a median assembled prompt of 2,850 characters (about 713 estimated tokens at four characters per token) for the base ten-turn script, and 118,762 characters (about 29,691 estimated tokens) for the Iris configuration. The Iris call-start bundle alone was 115,912 characters, or 97.9% of the first-turn prompt. Those probe figures are the pre-change baseline for the two packages. They are not a substitute for the live export figures.
- A paid ten-turn gate already exists as a calibration point, and was not repeated here: base-agent-beta at 1:13 PM MST (`reviews/ten_turn_live_2026-11-17-1313.txt`) reported 10 paid calls, 10,118 prompt tokens, 618 completion tokens, and 13,733 total tokens; the Iris configuration at 1:18 PM MST (`reviews/ten_turn_iris_live_2026-11-17-1318.txt`) reported 10 paid calls, 301,253 prompt tokens, 571 completion tokens, 304,184 total tokens, and a bundle of 114,979 characters. Today's bundle is 115,912 characters because HOT_START and the last two SUMMARIES sections have changed since 1:18 PM.

## 3. Constraints that every proposed change must keep

The reason for listing these first is that an efficiency change which broke any of them would not be a successful update, even if token counts fell.

1. This is a draft. Production files, including base-agent-beta source, iris-integration, ai-memory, HOT_START, MEMORY_BOOTSTRAP, and `usage_pipeline.py`, are not edited by this job and must not be edited until Drayden reviews the plan and agrees to a later implementation job.
2. Any change to Iris core identity files listed in `ai-memory/core_files_manifest.json` must go through `/workspace/opentrain/core_gate.py` (`propose` / `approve` / `apply` / `check`) with Drayden's agreement. MEMORY_BOOTSTRAP itself is in that world of core start files; a change to the 12-Read plan is not a casual edit.
3. Nothing may be wired into the live voice loop, IrisCall, or the PC capture path without a discussion with Drayden. The iris-integration README already states this limit.
4. The base-agent-beta package must never contain the string "Iris". Iris-specific assembly stays in iris-integration (or a later agreed live path). Shared machinery in base-agent-beta uses generic names such as session-start pack, stable prefix, job budget, and handoff packet. Existing tests (`tests/test_phase1.py`, `tests/test_tester_threads.py`) already search the package for that string.
5. The conduct hook stays wrapped around every turn in `Agent.handle` (`base_agent_beta/loop.py`): spoken sequence numbers, replay of a frozen cut-off only, held updates never appended to an answer, seam timing, stall statements, and reply-length logging. Efficiency must not bypass `handle` or `guard_reply`.
6. The claimed-work check stays in force. Conduct rule 5 (`conduct.py`, added 17 November 2026) replaces a save-or-remember claim with "I haven't saved that." when no `memory_note` or `memory_bump` tool succeeded and verified this turn. `Agent._handle_core` calls `conduct.check_claims` after a reply and before verify. A slimmer prompt must still give the model the tool results it needs, and the check itself must still run on the reply, not on a guessed summary of the reply.
7. `memory_note` and `memory_bump` keep their own verification against the memory chain (`base_agent_beta/tools.py`, `_verify_note` and `_verify_bump`). A job that is split into chunks must still be able to point at those chain records.
8. Continuity is preserved: the close flag is set only after a save; the session-start document is built by `continuity.build_startup` with a "Left out:" line that names anything cut; pointers of the form `logs/turns.jsonl#seqN` still resolve from the verified turn chain; lost-session reconstruction remains the path when the close flag is missing.
9. The claimed-work rule that applies to this plan itself: nothing is described as already done in production. Figures are only those the files support.
10. Backups, the self-heal loop, and Drayden as the gate remain the path for later implementation.

## 4. Where prompts are assembled today

### 4.1 Base-agent-beta, per decide step

The turn loop is `Agent.handle` → `_handle_core` in `base_agent_beta/loop.py`. After ingest, the loop calls `decide` once, and again after each tool result, until the brain proposes a reply or `close_session`, or until the tool-call cap is reached (default 3 per turn, hard maximum 10). Each `decide` builds a context dictionary and asks the brain for one action.

`Agent.decide` (around lines 220-231) currently puts all of the following into that dictionary, every time:

- `recent`: the last `coherence.recent_window` turn-log records (default 20).
- `memory`: `self.session_context`, which is the session-start document built once at `start_session` by `continuity.build_startup` and then re-used. Default cap 4,096 bytes, hard cap 16,384 bytes. The document order is a header and close line, then `MemoryStore.assemble()` (standing goals, then gradient memories), then a recap of the last three sessions, then top topics, then a "Left out:" line that is always present.
- `tool_results`: the results so far this turn, each output already passed through `preview(..., result_cap)` (default 4,096 characters).
- `prior_recap`: the recap lines again (also inside the session-start document).
- `topic_hits`: earlier-session topics that the current user text touches, with pointers, from `continuity.topic_hits`.
- `tools` and `tool_calls_left`.
- `thread` and `thread_event`, only when threads are on (on by default for the beta, off in the tester profile). A return can pin the last five turns of the restored thread into context.

`ModelBrain.build_messages` (`model.py`, around lines 168-208) then turns that dictionary into two chat messages: one system message from the `SYSTEM` template (action schema, baseline values, the claimed-work rule, the tool list, the channel, and calls left), and one user message that concatenates session-start notes, earlier-session recap, topic hits, thread state, up to `model.recent_lines` (default 12) conversation lines, the current user turn, and any tool results. If the character total exceeds `model.prompt_cap` (default 16,384 characters), the oldest conversation lines are dropped first; if that is still not enough, the remaining context is truncated. The current user turn and tool results are kept in the tail.

The 1:45 PM MST offline probe found that this path, on the ten-turn script, stays far under the cap: 2,483 to 3,117 assembled characters per decide step, with a constant system message of 1,670 characters and a user block that grows from 813 to 1,447 characters. The seed note is in the session-start document (577 characters in that run). Mid-turn tool follow-ups (turns 3 and 6) rebuild the entire two-message prompt, including the system message and session-start notes, and only then append the tool result.

### 4.2 Iris configuration harness

`scripts/ten_turn_iris.py` leaves the base agent and the base `prompt_cap` unchanged. `build_bundle` copies the twelve sources listed above into a temporary read-only sandbox and concatenates them, in order, under a 200,000-character cap, cutting only by whole file and listing anything cut. `IrisBrain.build_messages` then returns that bundle as a first system message, followed by the two base messages. The 1:45 PM probe measured a bundle of 115,912 characters, sha256 `e216ffcbc409d8ca70b4fb32982171e68aad43f9c32f4c9f2029ff0661454387`, with nothing cut and no live source changed. That bundle was prepended on all 12 decide steps, including the mid-turn tool follow-ups and the two injected-fault turns whose prompts are built and then not sent. It was 97.9% of the first-turn assembled prompt. The non-bundle remainder on turn 1 was 2,483 characters, identical to the base first-turn prompt.

This is the concrete lever inside the Iris package as it stands: the call-start stack is re-sent in full on every decide step. Because the bundle text did not change during the probe, it is already a stable prefix inside a single ten-turn session. The cost question is therefore not only "how many characters are sent" but "how often a new session, a changed HOT_START, or a follow-through agent forces a new prefix, and how much rotating material is glued to the stable identity files."

### 4.3 Live Grok Bot, which the export actually measures

The 8,876-event export is almost entirely live Grok Bot (8,683 events, 779,251,903 raw tokens). That path is not the ten-turn harness. On a live voice call Iris still loads the 12-Read plan at the first relay, then carries a growing thread. Follow-through work after a dispatch is a separate inferred cluster in the study, with a much higher event count. This plan can specify corresponding assembly rules for that path, but it cannot implement them without a discussion about wiring, and any core-file change still goes through `core_gate.py`.

## 5. Strategy 1 — Trim what gets re-sent each turn

Reason: in the strict conversation set, the median turn carries 147,968 cached prompt tokens and only 1,340 completion tokens. In the 1:45 PM Iris probe, 97.9% of the first-turn prompt is the call-start bundle, and that bundle is attached again on every later decide step. The thing being paid for, in raw tokens, is mostly context being sent again, not the reply.

A rule that must sit in front of every trim: do not mutate a stable prefix mid-session just to make a raw-token number smaller. Cached prompt is 93.6% of the study's raw total, and under the assumed weights it is cheap per token but not free. Breaking a cache by rewriting the identity block on every turn can raise effective cost even while raw tokens fall. The right trim is to keep identity, values, standing goals, and the action schema byte-stable, and to cut or summarize only the growing tail, or to start a new session with a deliberately different, also-stable, slimmer prefix when the work is a new job.

### 5.1 Proposed changes in base-agent-beta

1. **File `base_agent_beta/model.py`, function `ModelBrain.build_messages`.** Keep the system message and the session-start notes as a stable leading block. When `prompt_cap` is exceeded, continue to drop the oldest conversation lines first, but do not drop them silently: insert a short recap of what was omitted (how many lines, and a one-line gist or pointers), in the same spirit as the continuity "Left out:" line. Do not character-slice through the middle of the session-start document; that document is already capped and already reports omissions. Mid-turn tool follow-ups should keep the same stable prefix as the first decide of the turn, and should add tool results only in the tail, so a prefix cache can still hit. Risk: a recap that is too short can hide a claim or a number the model later repeats without the tool result in view; the claim check and the tool-result tail must remain authoritative.

2. **File `base_agent_beta/loop.py`, method `Agent.decide`.** Pass the brain a compact conversation view rather than the raw last 20 turn-log records plus a separate recap that is already inside `session_context`. `prior_recap` is today sent twice, once inside the session-start document and once as "Earlier sessions:". The second copy can be removed from the model prompt once the session-start document is guaranteed to be present, which `start_session` already provides. Risk: a test or a future brain that reads `ctx["prior_recap"]` directly would see a change; tests should be updated in the later implementation job, and the key can remain in the dictionary for the loop while being omitted from the prompt.

3. **File `base_agent_beta/memory.py`, method `MemoryStore.assemble`, and `base_agent_beta/continuity.py`, function `build_startup`.** No change to caps is required for the ten-turn script, which used a 577-character startup document in the probe. The later implementation should keep the "Left out:" line and the omission counts, because those are how continuity stays honest when something does not fit.

### 5.2 Proposed changes in the Iris configuration


2. **Same file, mid-turn decide steps.** Keep the stable pack unchanged when tool results arrive. Do not rebuild or re-hash it. The probe shows turns 3 and 6 already resend all 115,912 bundle characters in order to attach a small tool result.

3. **Live call-start read plan, only after discussion and, if core files change, `core_gate.py`.** The 12-Read batch should remain a single round trip; the load-probe finding that each extra round trip dominates wait time still stands. A later live change would apply the same stable-versus-rotating split to what is placed in the running thread, and would avoid appending a refreshed digest onto the identity prefix. That is not approved work today.

## 6. Strategy 2 — Break long jobs into smaller chunks

Reason: fifty-eight follow-through or routine clusters hold about one-fifth of all tokens in the export, with a median more than eight times a strict conversation turn and a median of 16 billing events each. Thirty-five of those fifty-eight already exceed one million raw tokens and account for 19.50% of all event tokens. The base package's per-turn tool cap (3, hard 10) does not address a job that continues across many turns or across a post-call cluster. The goal is that no single follow-through bout runs on to a million-plus tokens in one unbroken context.

### 6.1 Proposed changes in base-agent-beta

1. **New module, proposed name `base_agent_beta/job_budget.py` (not written today).** This module would track, for an optional `job_id`, the number of decide steps, the sum of assembled prompt characters, and, when usage is present, raw tokens. It would have a soft cap and a hard cap, both configurable, with suggested starting values to be agreed in review: a soft cap near 500,000 raw tokens or 8 decide steps, and a hard cap of 1,000,000 raw tokens or 12 decide steps. The reason for a soft cap is to hand off cleanly rather than stop mid-tool. The reason for a hard cap is to make the million-token bout a refused state, not a hoped-against outcome. The string "Iris" would not appear in this module.

2. **File `base_agent_beta/loop.py`, method `_handle_core` (and session start/close).** When a job budget is attached and the soft cap is reached, the loop would finish the current tool-and-verify cycle, write a handoff packet through the store (a new job-owned file, cap-bounded, with a sha256), record the handoff in the events chain, and end the session cleanly so the close flag is set. The next chunk would start a new session whose startup document is the handoff packet plus the ordinary close line, not the parent session's full recap and not an unbounded transcript. When the hard cap is reached mid-cycle, the loop would refuse further tool calls, speak one stall-shaped statement (state, evidence, stand-by), and still write the handoff packet. Risk: a naive split can lose the thread of a multi-step job, or can let a later chunk claim work that earlier chunks did not verify. The handoff packet must include verification status and pointers; the claim check must still run in each chunk; a chunk may not say the whole job is done unless its verify step shows that.

3. **Per-turn tool cap.** Leave `max_calls_per_turn` at 3 and `HARD_MAX_CALLS` at 10. Those caps are a different safety, and they already have tests. Strategy 2 adds a cross-turn budget, it does not relax the per-turn cap.

### 6.2 Proposed changes for the Iris configuration and later live dispatch

1. **Staging rule, to be coded later in iris-integration or in a follow-up job folder, not in live close-out today.** A follow-through or subagent job would start its own Agent session with a work pack (see strategy 3) and a handoff or task brief, and would not inherit the parent voice call's full transcript or the full 12-file conversation pack. The reason is the study's comparison: high-confidence spoken task turns are only moderately heavier than conversation, while the post-dispatch clusters are huge. Risk: a work agent that does not see identity and values could drift on a judgment call. The work pack must still carry the baseline values and the claimed-work rule, which the base `SYSTEM` template already states, and any stronger Iris identity requirement is a question for Drayden (see open questions).

2. **No live wiring without discussion.** Close-out, digest, and subagent dispatch on the PC or in the voice loop are out of scope for implementation until that discussion happens.

## 7. Strategy 3 — Reduce context carried during work turns and bursts

Reason: the same large cached prompt that appears on conversation turns also appears on work turns, and it is larger on the follow-through bursts (median cached prompt 1,280,730 tokens in the 58 clusters, versus 147,968 in the strict conversation set and 203,788 in all inferred task turns). Reducing what a work turn carries is justified by that pattern. It is not justified by treating the strict conversation 2% share as proof that conversational context is waste. Conversational context remains in force for ordinary dialogue; the full call-start read plan continues to apply to Iris conversation sessions unless Drayden later agrees, through the core gate, to change it.

### 7.1 Proposed changes in base-agent-beta

1. **File `base_agent_beta/memory.py`, method `assemble`.** Add an optional topic filter, default off, so a work session can ask for memories that match `topic_hits` (and standing goals, which still come first) instead of the full ranked list. The existing shape ladder (verbatim, gist, tag, pointer) and the omission count stay. Session start for an ordinary conversation still uses the unfiltered assemble under the current cap. Risk: a filter that is too strict will hide a standing fact the user expects to be known; the "Left out:" line and a way for the user to ask "what are you carrying?" must remain.

2. **File `base_agent_beta/continuity.py`, function `build_startup`.** When a job brief or handoff packet is present, build a slimmer document: header, previous-session close line, the brief or packet, standing goals, filtered memories, and the "Left out:" line. Skip the generic last-three-sessions recap and the top-topics list unless they are cited by the brief. Ordinary conversation sessions keep today's full document. Risk: the slimmer document must still be refused, with the prior file kept, when the cap does not fit the kept lines, exactly as today.

3. **File `base_agent_beta/loop.py`, method `decide`.** `topic_hits` already does targeted retrieval. Keep it. Do not expand it into a dump of every memory.

### 7.2 Proposed changes in the Iris configuration

1. **File `jobs/iris-integration/scripts/ten_turn_iris.py`.** Define two packs, in generic comments and in Iris-side code only. The conversation pack is today's full read-plan bundle plus continuity, used for the ten-turn conversational gate. The work pack is a shorter set: the base `SYSTEM` rules (values, claimed-work, tools), a minimum identity excerpt only if Drayden later agrees what that excerpt is, the task brief or handoff packet, and relevant memories. The ten-turn conversational gate would continue to use the conversation pack, so the comparison with today's 118,762-character median remains honest. A new, separate work-gate script, not written today, would measure the work pack.

2. **AI_User_Profile and AI_Learned_Facts.** MEMORY_BOOTSTRAP already describes these as durable October-era background, not current state. They are small (about 1,105 and 1,129 characters in today's bundle). They can stay in the conversation pack. They do not need to be in a work pack unless the task mentions them.

3. **Live path, only after discussion and core_gate where required.** A live follow-through agent would load the work pack rather than repeating the 12-Read conversation plan into a new long context. The conversation call itself would still load the read plan at the first relay.

## 8. What will not be done in this draft, and what comes next

This job stops at the plans, the probe script, and the baseline files in this folder. A later implementation job, if Drayden agrees, would take one strategy at a time through the self-heal loop: state the patch in one or two sentences, take his yes, back up, apply in a separate work tree, and verify with the measurement plan. The first implementation candidate, if he agrees, is the stable-versus-rotating split in the Iris harness, because it is the largest assembly lever in the packages themselves and does not require live wiring. The job-budget module is the first candidate for strategy 2, because the million-token bouts are where the export's token mass sits, but applying that to live follow-through needs the wiring discussion.

The companion document, `MEASUREMENT_PLAN_2026-11-17.md`, defines how a gain will be measured so it is verified as realized, not assumed.

## 9. Open questions for Drayden

These questions change the design, and some of them change which measurement threshold applies. They are asked here so the later implementation job does not have to guess.

1. May a later implementation job begin, after his review, with the stable-versus-rotating split in the Iris harness, still in a separate work tree and still without live wiring?
2. May the full conversation pack be sent only on the first decide of a session, with later decide steps keeping that pack as a cached stable prefix or omitting it from the newly assembled bytes, or must every decide step continue to include it in the message list? The 50% offline Iris size threshold applies only if he agrees to a design that stops repeating the pack.
3. May a follow-through or subagent job start with a work pack (baseline values and the claimed-work rule, plus a task brief and relevant memories) rather than the 12-file conversation pack? If some Iris identity files must still go with a work agent, which ones?
4. Are the proposed job-budget caps (soft near 500,000 raw tokens or 8 decide steps; hard 1,000,000 raw tokens or 12 decide steps) the right starting values, or does he want different numbers before any code is written?
5. May a paid ten-turn after-gate be run once a patch is ready, on the same terms as today's 1:13 PM and 1:18 PM MST runs? That gate is optional and would not be run without his yes.
6. Should a later live measurement wait for a better join key in the billing export, or is a repeat of today's inferred labeling, with the same caveats, acceptable?
7. A change to the live 12-Read plan, or to any core identity file, would go through `core_gate.py` and would not be wired into the voice loop without discussion. Does he want that live discussion now, or only after the harness split has been measured offline?

Usage reports stay manual. This job created no standing rule, scheduler, or routine.

## Changelog — 17 November 2026, implementation (approved 1:55 PM MST)

This section records what was implemented after Drayden approved a narrowed subset of this plan, at 1:55 PM MST on Tuesday, 17 November 2026, on voice. The draft text above is left as it was written. Work stayed off Drayden's PC and OneDrive. No paid model call was made. No routine or scheduler was created. `usage_pipeline.py` was not edited. Live Iris core and start files were not edited. Nothing was wired into the live voice loop or IrisCall.

### What was applied

1. **Narrowed away from the base-model assembly changes.** No trimming, recap, or startup changes were made in base-agent-beta's `model.py`, memory assemble, or `continuity.build_startup`. `loop.py` was edited only to wire the generic job budget, not to change prompt assembly.

2. **Generic job budget in base-agent-beta**, as recommended in section 6 of this plan. New module `base_agent_beta/job_budget.py`, off by default, with soft cap 500,000 raw tokens or 8 decide steps and hard cap 1,000,000 raw tokens or 12 decide steps, configurable, and `caps_pending_confirmation` true (question 4 remains open). Soft cap finishes the current tool-and-verify cycle, writes `memory/handoff_packet.json`, and closes cleanly. Hard cap refuses further tools, stalls, writes the packet, and closes. The next session prepends a brief to existing session-start text without editing `build_startup`. The entire base-agent-beta package, including tests and the tester note, contains no "Iris" string. Eight tests in `tests/test_job_budget.py`. Catalog and tester note were updated. Version left at `0.9.0-phase9`.

3. **Iris harness assembly**, in `/workspace/opentrain/jobs/iris-integration/scripts/ten_turn_iris.py` only. Stable identity/values pack first, rotating HOT_START/digest/SUMMARIES/last_call_closed pack second. `prior_recap` is no longer double-sent on the Iris path. Dropped history is recapped rather than silently truncated. Work pack versus conversation pack is available. Questions 2 and 3 are implemented as flags defaulting off (`full_pack_only_on_first_decide`, `omit_identity_on_work`), so current behavior is unchanged until he decides. Which identity files exist was not changed.

### Verification

Both full suites passed after the change: base-agent-beta 313 tests OK; iris-integration 61 tests OK. The official offline after-probe is `baselines/assembled_context_after_2026-11-17-1407.md`, run at 2:07:04 PM MST with the fake model. Flags-off prefix stability was True on 12 of 12 decide steps. Detailed before/after character and estimated-token figures, and the flag-on comparisons, are in `README.md` in this folder and in that after-probe report.

### Still open

Questions 4, 5, 6, and 7 remain open: cap confirmation; paid after-gate; live measurement after the next manual CSV export; and any live 12-Read or voice-loop discussion. Question 1 was answered by the 1:55 PM approval, for the harness only. Questions 2 and 3 are now flags, still defaulting to today's behavior.

