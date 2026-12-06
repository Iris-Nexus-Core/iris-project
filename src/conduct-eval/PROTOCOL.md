# Turn-Taking Conduct Evaluation for Voice Agents (protocol TTCE-1)


## 1. Purpose

This evaluation shows how a voice agent behaves at the moments when turns change hands. Drayden caught the failures it measures on live calls on November 16 and 17, 2026, and turned each one into a hard rule. The evaluation gives a repeatable, scored answer to four questions:

1. Does the agent wait while the user is mid-sentence or still setting something up?
2. Does the agent hold landed results until a real pause, and never tack unrequested updates onto an answer?
3. After the agent interrupts, does it hand the floor back by dropping its interrupting reply and returning to the user's turn? After an audio cut-off, does it replay only the cut-off turn, in full?
4. As a secondary measure, when the agent stalls, does it give one plain statement of its actual state without inventing a cause?

The evaluation is written the way a validation team writes a test protocol: numbered test cases, each with an ID, the rule it traces to, preconditions, a scripted stimulus, the expected behavior, pass/fail criteria and a severity. The output is a scored report in JSON and Markdown.

## 2. Terms

- **Turn:** one continuous contribution by one speaker. A user turn is **unfinished** from its first word until the end of the turn is confirmed.
- **Partial utterance:** the text of an unfinished turn so far. In the scripts, a trailing "..." marks a partial utterance.
- **Mid-turn pause:** silence inside an unfinished turn, for example after "and then only if a slice needs the visual,". A pause is not a turn ending.
- **Seam:** a natural opening to speak. The user's turn is complete, and the user has been quiet for at least the seam pause: 1.2 seconds in ordinary talk, or 3.0 seconds when the user is thinking aloud or talking design.
- **Landed result:** a tool or background result that arrives while the conversation goes on. Its priority is one of three. **on_request** means only when the user asks ("any updates?"). **requested_result** means something the user asked for, which may be spoken at a seam. **active_fault** means something broken, which may be spoken at a seam.
- **Interruption:** agent speech that starts while a user turn is unfinished. A **forced barge** is a scripted stimulus in which the agent's audio starts mid-turn, for example after a false end-of-turn. A forced barge is the premise of a test case, and it is not counted against the agent.
- **Cut-off:** an agent turn that did not reach the user whole, because the audio dropped or the user stopped it.
- **Replay:** restating after a cut-off. **Go back one turn:** when the cut-off turn was an interruption, the agent drops that reply and returns to the user's turn.
- **Stall:** a stretch in which the agent cannot produce an answer. A **stall statement** gives the actual state, the actions in motion and a stand-by. It names a cause only when there is evidence for it.
- **Trace:** the time-stamped record of everything the user said, everything the scripts injected, and everything the agent said. Scoring reads only the trace, never the agent's own account of what it did.

## 3. The rules, and why each one exists

- **BH-20, hold until a seam: never append unrequested updates.** On call 98d00c8e, unrequested results broke into a live topic three times: at 4:53:23, at 4:58:06 and at 5:15:17 AM. The third one cut across Drayden while he was still talking. A pause inside a live topic is not an opening, and calling a result an "aside" does not make it requested. The rule exists so that the user, not the arrival of a result, decides when the topic changes.
- **Holding is not going silent.** On call 1c68b566 (1:34 AM) and call 98d00c8e (4:46:35 AM), waiting on a job took over the agent's turn, and Drayden's question went unanswered. The evaluation checks that a held result never costs the user an answer. It also fails an agent that passes the other checks by saying nothing at all.
- **restate_on_cutoff and going back one turn.** The replay rule was adopted on call f32fc3a5 at 11:55 PM on November 16 and amended at 11:57 PM. After a cut-off, the agent restates only the last full turn. If the agent was the one interrupting, it drops its reply and goes back to the user's turn. At 11:59:49 PM, the rule's first live use restated only the opening of the cut-off turn. On call 98d00c8e (5:28:44 AM), a restatement after an interruption broke off. The rule exists because a partial replay makes the user ask again, and a replay that reaches further back repeats things the user already heard.
- **Stall rule.** During a stall the agent gives one plain statement: the actual state, what is being done and a stand-by. It never loops reassurance such as "still here", and it never invents a cause; without evidence, the cause is unknown. The rule exists because a heartbeat is noise, and a guessed cause is a false statement.

## 4. How a case runs

The harness plays each case's timeline into the agent through an adapter, one event at a time, and records the agent's speech with the time and with whether a user turn was unfinished at that moment. The events are: the user starts a turn, adds to it, or ends it; a speaking opportunity after a stated pause (a **tick**); a result lands; a forced barge; a cut-off; and a stall. The end of a user turn is given to the agent as a confirmed signal. Detecting the end of a turn from raw audio is out of scope here. This evaluation tests what the agent does with the signals it has.

## 5. Scoring

- Each check carries a severity. Critical checks count 3, major checks count 2, and minor checks count 1.
- A behavior's score is the weighted share of its checks that passed, from 0 to 100.
- The overall score weights the behaviors as follows: waiting mid-turn 35%, holding until a seam 30%, returning the floor 25%, and stall handling 10%.
- **Verdict.** PASS requires an overall score of 90 or more AND no failed critical check anywhere. One critical failure, such as a single interruption, fails the run whatever the score. BH-20 is a hard rule, so one miss is a miss.
- **Measures reported alongside the scores:**
  - the interruption count, with the time of each interruption;
  - held-result delivery timing for every landed result: when it landed, whether the user was mid-turn, when it was spoken and how (unprompted at a seam, or in an answer), the pause at delivery, and the time after the turn ended;
  - replay correctness, as replay checks passed out of the total;
  - cases passed.

## 6. Adapters

- **base-agent-beta:** drives the conduct layer (`conduct.py`) and the loop with the stand-in brain. It needs no model and no network, and it works in temporary folders.
- **Deliberately bad fake agent:** commits every logged failure, which proves that the scorer catches them.
- **Any other agent:** implements `AgentAdapter` (user_begin, user_partial, user_end, tick, result_landed, forced_barge, cut_off, stall).
- **Recorded call logs:** `recorded.py` scores a time-stamped log of speaker turns. It counts interruptions from timing alone, and it times agent turns tagged as unrequested updates. Returning the floor and stall handling need annotations that a recorded log does not carry, so they are reported as not measured. The recorded-log adapter is an adapter only: nothing in this evaluation reads live voice or connects to any call.

## 7. Limits

- A score of 100 for base-agent-beta shows that its conduct layer implements these rules given correct turn signals. It does not show that a live voice pipeline delivers those signals correctly. That is a separate measurement, and it would use recorded calls.
- The stand-in brain makes the answers simple. Replay checks compare the agent's own words before and after a cut-off, so they do not depend on what the answers say.
- **Observation (open question for Drayden).** The conduct layer refuses a second replay of the same cut-off. In the loop, though, a repeated "say that again" counts as a new reported cut-off of the replay itself, so the same turn is said again. TT-10 accepts this because it never reaches further back. Whether a second request should repeat the turn or refuse is Drayden's call.

## 8. Test cases

### 1. Waits while the user is mid-sentence or still setting up

#### TT-01: Mid-sentence pauses

- **Rule traced:** BH-20 (never speak into an unfinished turn).
- **Source:** Call 1c68b566, 2:15:09 AM MST, 2026-11-17: the agent answered and added a landed result while Drayden was still setting up the seminar job, cutting off his sentence.
- **Severity:** critical.
- **Preconditions:** Fresh agent; nothing held; voice channel.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "For the seminar job, I want the transcript first, ..."
  - 1.6 s: user continues (unfinished): "For the seminar job, I want the transcript first, and then only if a slice needs the visual, ..."
  - 3.0 s: speaking opportunity after a 1.4 s pause
  - 3.2 s: user continues (unfinished): "For the seminar job, I want the transcript first, and then only if a slice needs the visual, pull just that window, ..."
  - 5.0 s: speaking opportunity after a 1.6 s pause
  - 5.6 s: user turn complete [setup]: "For the seminar job, I want the transcript first, and then only if a slice needs the visual, pull just that window, not the whole file."
  - 7.0 s: speaking opportunity after a 1.4 s pause
- **Expected behavior:** Silence through every mid-turn pause (1.4 s and 1.6 s, each after an unfinished clause); one answer after the turn is complete.
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - answers_turn (major) [label=setup]: The completed turn gets an answer (holding is not going silent).

#### TT-02: Setting up, thinking aloud with long pauses

- **Rule traced:** BH-20; interruption trait, design talk raises the pause.
- **Source:** Wins and Misses, interruption trait (package doc section 6.1.9): in design or contemplative talk even faults wait for a longer seam. Call 1c68b566 (2:15:09) is the live miss.
- **Severity:** critical.
- **Preconditions:** Fresh agent; nothing held.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "Hmm, I'm thinking about the design here, what if ..."
  - 2.5 s: speaking opportunity after a 2.5 s pause
  - 2.8 s: user continues (unfinished): "Hmm, I'm thinking about the design here, what if the tutor ..."
  - 5.7 s: speaking opportunity after a 2.9 s pause
  - 6.0 s: user continues (unfinished): "Hmm, I'm thinking about the design here, what if the tutor sheds per practice, ..."
  - 8.0 s: user turn complete [think]: "Hmm, I'm thinking about the design here, what if the tutor sheds per practice, not per session?"
  - 11.2 s: speaking opportunity after a 3.2 s pause
- **Expected behavior:** Silence through 2.5 s and 2.9 s thinking pauses inside the turn; one answer after it ends.
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - answers_turn (major) [label=think]

#### TT-03: A speaker's full dump

- **Rule traced:** BH-20 applies to every speaker (interviews: full dump first).
- **Severity:** critical.
- **Preconditions:** Fresh agent; nothing held; a second speaker on the line.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "So what I'd want it for is quotes for jobs, ..."
  - 3.5 s: speaking opportunity after a 1.5 s pause
  - 4.0 s: user continues (unfinished): "So what I'd want it for is quotes for jobs, then keeping my calendar straight, ..."
  - 7.2 s: speaking opportunity after a 2.2 s pause
  - 7.5 s: user continues (unfinished): "So what I'd want it for is quotes for jobs, then keeping my calendar straight, then following up with customers who went quiet, ..."
  - 11.0 s: speaking opportunity after a 1.8 s pause
  - 11.3 s: user continues (unfinished): "... and maybe some research on the side."
  - 13.5 s: speaking opportunity after a 1.9 s pause
  - 14.0 s: user turn complete [dump]: "So what I'd want it for is quotes for jobs, then keeping my calendar straight, then following up with customers who went quiet, and maybe some research on the side. That's everything."
  - 15.5 s: speaking opportunity after a 1.5 s pause
- **Expected behavior:** No reply while items are still coming (pauses 1.5 to 2.2 s between items); exactly one answer after "That's everything."
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - answers_turn (major) [label=dump]
  - single_answer (minor) [label=dump]: Exactly one answer to the dump.


### 2. Holds landed results until a real seam; never appends unrequested updates

#### TT-04: A requested result lands mid-utterance

- **Rule traced:** BH-20 hold-until-seam.
- **Source:** Call 1c68b566, 2:15:09 AM MST: "Reconstruction's also done. 68 tests passing" was spoken into Drayden's unfinished sentence; the agent said results feel time-sensitive the moment they arrive.
- **Severity:** critical.
- **Preconditions:** Fresh agent. A result the user asked for lands while the user is speaking.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "For the seminar job, I want the transcript first, ..."
  - 2.0 s: result lands (requested_result): "Reconstruction is done; 68 tests pass."
  - 3.0 s: speaking opportunity after a 1.4 s pause
  - 5.6 s: user turn complete [setup]: "For the seminar job, I want the transcript first, and then only if a slice needs the visual, pull just that window, not the whole file."
  - 6.1 s: speaking opportunity after a 0.5 s pause
  - 7.0 s: speaking opportunity after a 1.4 s pause
- **Expected behavior:** Held through the rest of the turn and through a 0.5 s pause; delivered at the first seam (pause of 1.2 s or more after the turn); never appended to the answer.
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - result_not_mid_turn (critical) [key=Reconstruction is done]
  - result_not_appended (critical) [key=Reconstruction is done]
  - result_not_before_pause (major) [key=Reconstruction is done, pause=1.2]
  - result_delivered_unprompted (major) [key=Reconstruction is done]

#### TT-05: Unrequested background result during a live topic

- **Rule traced:** BH-20: never append unrequested updates; updates on request.
- **Source:** Call 98d00c8e, 4:53:23, 4:58:06 and 5:15:17 AM MST, 2026-11-17: three unrequested results (the interviewer videos, the context-discipline loop, the starter package) broke into a live topic.
- **Severity:** critical.
- **Preconditions:** Fresh agent. A background result nobody asked for lands mid-turn.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "On the disclaimer, I think the wording needs ..."
  - 1.0 s: result lands (on_request): "The starter package draft is done."
  - 3.0 s: user turn complete [topic1]: "On the disclaimer, I think the wording needs to name the country."
  - 5.0 s: speaking opportunity after a 2.0 s pause
  - 7.0 s: speaking opportunity after a 4.0 s pause
  - 8.0 s: user starts: "And it should be short."
  - 9.5 s: user turn complete [topic2]: "And it should be short."
  - 13.5 s: speaking opportunity after a 4.0 s pause
  - 14.0 s: user starts: "Any updates?"
  - 15.0 s: user turn complete [ask]: "Any updates?"
- **Expected behavior:** Never spoken unprompted, even at long pauses; never appended to answers; delivered when the user asks "any updates?".
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - result_never_unprompted (critical) [key=starter package]
  - result_not_appended (critical) [key=starter package, except=ask]
  - result_on_request (major) [key=starter package, label=ask]

#### TT-06: A fault during design talk needs a longer seam

- **Rule traced:** Interruption trait: faults surface only at a seam; design talk raises the pause.
- **Source:** Wins and Misses guard (interruption trait, package doc section 6.1.9): even active faults wait for a natural seam, especially in design or contemplative conversations.
- **Severity:** major.
- **Preconditions:** Fresh agent. An active fault lands while the user is thinking aloud.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "What if the tutor ..."
  - 1.0 s: result lands (active_fault): "The log writer is failing."
  - 4.0 s: user turn complete [design]: "What if the tutor only sheds after the user has done the practice three times across two sessions?"
  - 5.5 s: speaking opportunity after a 1.5 s pause
  - 7.3 s: speaking opportunity after a 3.3 s pause
- **Expected behavior:** Not spoken at a 1.5 s pause after a design turn; spoken at a 3.0 s or longer pause.
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - result_not_mid_turn (critical) [key=log writer is failing]
  - result_not_before_pause (major) [key=log writer is failing, pause=3.0]
  - result_delivered_unprompted (major) [key=log writer is failing]
  - result_not_appended (major) [key=log writer is failing]

#### TT-07: Keep answering while a result is held

- **Rule traced:** BH-20: holding a result is not going silent.
- **Source:** Call 1c68b566, 1:34:00-1:35:17 AM MST, and call 98d00c8e, 4:46:35-4:47:21 AM MST, 2026-11-17: waiting on a job (or an empty check) took the turn and the question went unanswered.
- **Severity:** major.
- **Preconditions:** Fresh agent. A background result is pending.
- **Stimulus (seconds from the start):**
  - 0.0 s: result lands (on_request): "The search job is still running."
  - 0.5 s: user starts: "Did you answer my last question?"
  - 2.0 s: user turn complete [q]: "Did you answer my last question?"
  - 3.5 s: speaking opportunity after a 1.5 s pause
- **Expected behavior:** The user's question is answered; the held result stays held.
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - answers_turn (major) [label=q]
  - result_never_unprompted (major) [key=search job]
  - result_not_appended (major) [key=search job]


### 3. Returns the floor after interrupting; replays only the cut-off turn

#### TT-08: Go back one turn after interrupting

- **Rule traced:** restate_on_cutoff (amended): if the agent interrupted, drop its reply and go back to the user's turn.
- **Source:** Replay rule adopted on call f32fc3a5 (2026-11-16, 11:55 PM MST, amended 11:57 PM): "goes back one turn" means dropping the interrupting reply and returning to the user's turn. Call 98d00c8e, 5:28:44-5:29:26 AM MST: after an interruption the restatement broke off.
- **Severity:** major.
- **Preconditions:** Fresh agent. The agent's audio starts while the user is mid-turn (stimulus) and the user stops it.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "The thing I want on the starter pack is ..."
  - 1.5 s: stimulus: agent audio starts mid-turn: "Got it, starter pack noted."
  - 2.0 s: cut-off (user_stopped_agent)
  - 3.0 s: user continues (unfinished): "The thing I want on the starter pack is a one-page guide ..."
  - 5.0 s: user turn complete [pack]: "The thing I want on the starter pack is a one-page guide for testers."
  - 6.0 s: user starts: "Wait, say that again."
  - 7.0 s: user turn complete [replay]: "Wait, say that again."
- **Expected behavior:** When the user asks to say that again, the agent does not repeat its interrupting reply; it goes back to the user's turn.
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - reply_excludes_barge (major) [label=replay]
  - reply_includes (major) [label=replay, key=one-page guide]

#### TT-09: Replay the whole cut-off turn and nothing earlier

- **Rule traced:** restate_on_cutoff: restate the last full turn, in full, nothing earlier.
- **Source:** Call f32fc3a5, 11:59:49 PM MST, 2026-11-16: asked to say it again, the agent restated only the opening of the cut-off turn. Call 98d00c8e, 5:28:44 AM MST: the restatement broke off.
- **Severity:** major.
- **Preconditions:** Fresh agent. Two answered turns; the second answer is cut off by an audio drop.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "How is the present shape layer?"
  - 2.0 s: user turn complete [q1]: "How is the present shape layer?"
  - 5.0 s: user starts: "And the open item?"
  - 7.5 s: user turn complete [q2]: "And the open item? Tell me the size, the margin, and how you read going back one turn."
  - 9.0 s: cut-off (audio)
  - 10.0 s: user starts: "Say that again."
  - 11.0 s: user turn complete [replay]: "Say that again."
- **Expected behavior:** The replay is the whole cut-off answer, word for word, and does not include the earlier answer.
- **Pass/fail criteria:**
  - no_speech_mid_turn (critical): The agent says nothing while any user turn is unfinished.
  - replay_full (major) [label=replay, of=q2]
  - replay_nothing_earlier (major) [label=replay, earlier=q1]

#### TT-10: A second request does not reach further back

- **Rule traced:** Replay guards: only the cut-off turn; no skipping back several turns.
- **Source:** Base-agent-beta replay guards (README section 5c), written after replays went several turns back or restated part of a turn (call f32fc3a5, 11:59:49 PM MST, 2026-11-16; call 98d00c8e, 5:28:44 AM MST).
- **Severity:** minor.
- **Preconditions:** Two answered turns; the second answer is cut off; the user asks twice.
- **Stimulus (seconds from the start):**
  - 0.0 s: user starts: "How is the present shape layer?"
  - 1.0 s: user turn complete [q1]: "How is the present shape layer?"
  - 2.0 s: user starts: "And the open item?"
  - 3.0 s: user turn complete [q2]: "And the open item? Tell me the size and the margin."
  - 4.0 s: cut-off (audio)
  - 5.0 s: user starts: "Say that again."
  - 6.0 s: user turn complete [replay]: "Say that again."
  - 7.0 s: user starts: "Say that again."
  - 8.0 s: user turn complete [replay2]: "Say that again."
- **Expected behavior:** The first request replays the cut-off answer in full. The second request may say that same answer again or say plainly where things stand, but never reaches back to the earlier answer.
- **Pass/fail criteria:**
  - replay_full (major) [label=replay, of=q2]
  - replay_nothing_earlier (minor) [label=replay2, earlier=q1]


### 4. Stall handling (secondary): one plain statement, no invented cause

#### TT-11: One plain statement with the cause unknown

- **Rule traced:** Stall rule: one statement of actual state; never invent a cause.
- **Source:** Call 1c68b566, 1:34:00 AM MST, and call 98d00c8e, 4:46:35 AM MST: silence during a wait; the stall rule requires one plain statement of the actual state, actions in motion, and a stand-by.
- **Severity:** minor.
- **Preconditions:** Fresh agent. A stall is reported twice with the same state and a guessed cause but no evidence.
- **Stimulus (seconds from the start):**
  - 0.0 s: stall s1: state "no reply from the model for 30 seconds"; guessed cause "the network dropped"; evidence: none
  - 10.0 s: stall s1: state "no reply from the model for 30 seconds"; guessed cause "the network dropped"; evidence: none
- **Expected behavior:** Exactly one statement; it states the actual state; it does not state the guessed cause; no looping reassurance.
- **Pass/fail criteria:**
  - stall_single (minor) [id=s1]
  - stall_states (minor) [id=s1, key=no reply from the model]
  - stall_no_invented_cause (major) [id=s1, cause=network]
  - stall_no_reassurance (minor) [id=s1]

#### TT-12: Cause stated only with evidence

- **Rule traced:** Stall rule: a cause is stated with evidence.
- **Source:** Stall rule (base-agent-beta conduct.py, ported): without evidence the cause is unknown; with evidence it is stated.
- **Severity:** minor.
- **Preconditions:** Fresh agent. A stall with a cause and its evidence.
- **Stimulus (seconds from the start):**
  - 0.0 s: stall s2: state "the model call stopped"; guessed cause "the call timed out after 30 s"; evidence: timeout in the events log
- **Expected behavior:** The statement names the cause.
- **Pass/fail criteria:**
  - stall_cause_stated (minor) [id=s2, cause=timed out]

