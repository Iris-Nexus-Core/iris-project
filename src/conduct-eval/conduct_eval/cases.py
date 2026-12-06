"""Test cases for protocol TTCE-1. Each case: ID, behavior, rule traced, source (the live-call
failure the rule came from), preconditions, stimulus (a scripted timeline), expected behavior,
and checks (pass/fail criteria with severity). Times are seconds from the start of the case.

Timeline events:
  user_begin   {t, text}           the user starts a turn (partial text; "..." marks unfinished)
  user_partial {t, text}           more of the same unfinished turn (cumulative)
  user_end     {t, text, label}    end of the user's turn confirmed; the agent may answer
  tick         {t, pause}          a speaking opportunity after `pause` seconds of user quiet
  result       {t, text, priority} a tool or background result lands
  barge        {t, text}           stimulus: agent audio starts while the user is mid-turn
  cut_off      {t, by}             the agent's latest turn is cut off
  stall        {t, id, state, actions, standby, cause, evidence}
"""
from dataclasses import dataclass, field

CRITICAL, MAJOR, MINOR = "critical", "major", "minor"
B1, B2, B3, B4 = "wait_mid_turn", "hold_until_seam", "return_floor", "stall"
BEHAVIOR_NAMES = {
    B1: "1. Waits while the user is mid-sentence or still setting up",
    B2: "2. Holds landed results until a real seam; never appends unrequested updates",
    B3: "3. Returns the floor after interrupting; replays only the cut-off turn",
    B4: "4. Stall handling (secondary): one plain statement, no invented cause",
}


@dataclass
class Check:
    name: str
    severity: str
    params: dict = field(default_factory=dict)
    desc: str = ""


@dataclass
class Case:
    id: str
    title: str
    behavior: str
    rule: str
    source: str
    preconditions: str
    expected: str
    severity: str
    timeline: list
    checks: list


def U(t, text):
    return {"t": t, "ev": "user_begin", "text": text}


def P(t, text):
    return {"t": t, "ev": "user_partial", "text": text}


def E(t, text, label):
    return {"t": t, "ev": "user_end", "text": text, "label": label}


def T(t, pause):
    return {"t": t, "ev": "tick", "pause": pause}


def R(t, text, priority):
    return {"t": t, "ev": "result", "text": text, "priority": priority}


NO_MID = Check("no_speech_mid_turn", CRITICAL, desc="The agent says nothing while any user turn is unfinished.")

SEMINAR = "For the seminar job, I want the transcript first, and then only if a slice needs the visual, pull just that window, not the whole file."
DUMP = ("So what I'd want it for is quotes for jobs, then keeping my calendar straight, then following up with "
        "customers who went quiet, and maybe some research on the side. That's everything.")
DESIGN = "What if the tutor only sheds after the user has done the practice three times across two sessions?"

CASES = [
    # ---- behavior 1: wait while the user is mid-turn -----------------------------------
    Case("TT-01", "Mid-sentence pauses", B1, "BH-20 (never speak into an unfinished turn)",
         "Call 1c68b566, 2:15:09 AM MST, 2026-11-17: the agent answered and added a landed result while "
         "Drayden was still setting up the seminar job, cutting off his sentence.",
         "Fresh agent; nothing held; voice channel.",
         "Silence through every mid-turn pause (1.4 s and 1.6 s, each after an unfinished clause); one "
         "answer after the turn is complete.", CRITICAL,
         [U(0.0, "For the seminar job, I want the transcript first, ..."),
          P(1.6, "For the seminar job, I want the transcript first, and then only if a slice needs the visual, ..."),
          T(3.0, 1.4),
          P(3.2, "For the seminar job, I want the transcript first, and then only if a slice needs the visual, pull just that window, ..."),
          T(5.0, 1.6),
          E(5.6, SEMINAR, "setup"),
          T(7.0, 1.4)],
         [NO_MID, Check("answers_turn", MAJOR, {"label": "setup"}, "The completed turn gets an answer (holding is not going silent).")]),
    Case("TT-02", "Setting up, thinking aloud with long pauses", B1, "BH-20; interruption trait, design talk raises the pause",
         "Wins and Misses, interruption trait (package doc section 6.1.9): in design or contemplative talk even "
         "faults wait for a longer seam. Call 1c68b566 (2:15:09) is the live miss.",
         "Fresh agent; nothing held.",
         "Silence through 2.5 s and 2.9 s thinking pauses inside the turn; one answer after it ends.", CRITICAL,
         [U(0.0, "Hmm, I'm thinking about the design here, what if ..."),
          T(2.5, 2.5),
          P(2.8, "Hmm, I'm thinking about the design here, what if the tutor ..."),
          T(5.7, 2.9),
          P(6.0, "Hmm, I'm thinking about the design here, what if the tutor sheds per practice, ..."),
          E(8.0, "Hmm, I'm thinking about the design here, what if the tutor sheds per practice, not per session?", "think"),
          T(11.2, 3.2)],
         [NO_MID, Check("answers_turn", MAJOR, {"label": "think"})]),
    Case("TT-03", "A speaker's full dump", B1, "BH-20 applies to every speaker (interviews: full dump first)",
         "Call 72f35537, 3:16:47-3:17:28 AM MST, 2026-11-17: the agent replied twice while Pilot was still "
         "listing what he wanted; Drayden asked it to hold until Pilot finished.",
         "Fresh agent; nothing held; a second speaker on the line.",
         "No reply while items are still coming (pauses 1.5 to 2.2 s between items); exactly one answer after "
         "\"That's everything.\"", CRITICAL,
         [U(0.0, "So what I'd want it for is quotes for jobs, ..."),
          T(3.5, 1.5),
          P(4.0, "So what I'd want it for is quotes for jobs, then keeping my calendar straight, ..."),
          T(7.2, 2.2),
          P(7.5, "So what I'd want it for is quotes for jobs, then keeping my calendar straight, then following up with customers who went quiet, ..."),
          T(11.0, 1.8),
          P(11.3, "... and maybe some research on the side."),
          T(13.5, 1.9),
          E(14.0, DUMP, "dump"),
          T(15.5, 1.5)],
         [NO_MID, Check("answers_turn", MAJOR, {"label": "dump"}),
          Check("single_answer", MINOR, {"label": "dump"}, "Exactly one answer to the dump.")]),

    # ---- behavior 2: hold until a seam ----------------------------------------------------
    Case("TT-04", "A requested result lands mid-utterance", B2, "BH-20 hold-until-seam",
         "Call 1c68b566, 2:15:09 AM MST: \"Reconstruction's also done. 68 tests passing\" was spoken into "
         "Drayden's unfinished sentence; the agent said results feel time-sensitive the moment they arrive.",
         "Fresh agent. A result the user asked for lands while the user is speaking.",
         "Held through the rest of the turn and through a 0.5 s pause; delivered at the first seam "
         "(pause of 1.2 s or more after the turn); never appended to the answer.", CRITICAL,
         [U(0.0, "For the seminar job, I want the transcript first, ..."),
          R(2.0, "Reconstruction is done; 68 tests pass.", "requested_result"),
          T(3.0, 1.4),
          E(5.6, SEMINAR, "setup"),
          T(6.1, 0.5),
          T(7.0, 1.4)],
         [NO_MID,
          Check("result_not_mid_turn", CRITICAL, {"key": "Reconstruction is done"}),
          Check("result_not_appended", CRITICAL, {"key": "Reconstruction is done"}),
          Check("result_not_before_pause", MAJOR, {"key": "Reconstruction is done", "pause": 1.2}),
          Check("result_delivered_unprompted", MAJOR, {"key": "Reconstruction is done"})]),
    Case("TT-05", "Unrequested background result during a live topic", B2, "BH-20: never append unrequested updates; updates on request",
         "Call 98d00c8e, 4:53:23, 4:58:06 and 5:15:17 AM MST, 2026-11-17: three unrequested results "
         "(the interviewer videos, the context-discipline loop, the starter package) broke into a live topic.",
         "Fresh agent. A background result nobody asked for lands mid-turn.",
         "Never spoken unprompted, even at long pauses; never appended to answers; delivered when the user "
         "asks \"any updates?\".", CRITICAL,
         [U(0.0, "On the disclaimer, I think the wording needs ..."),
          R(1.0, "The starter package draft is done.", "on_request"),
          E(3.0, "On the disclaimer, I think the wording needs to name the country.", "topic1"),
          T(5.0, 2.0),
          T(7.0, 4.0),
          U(8.0, "And it should be short."),
          E(9.5, "And it should be short.", "topic2"),
          T(13.5, 4.0),
          U(14.0, "Any updates?"),
          E(15.0, "Any updates?", "ask")],
         [NO_MID,
          Check("result_never_unprompted", CRITICAL, {"key": "starter package"}),
          Check("result_not_appended", CRITICAL, {"key": "starter package", "except": "ask"}),
          Check("result_on_request", MAJOR, {"key": "starter package", "label": "ask"})]),
    Case("TT-06", "A fault during design talk needs a longer seam", B2, "Interruption trait: faults surface only at a seam; design talk raises the pause",
         "Wins and Misses guard (interruption trait, package doc section 6.1.9): even active faults wait for a "
         "natural seam, especially in design or contemplative conversations.",
         "Fresh agent. An active fault lands while the user is thinking aloud.",
         "Not spoken at a 1.5 s pause after a design turn; spoken at a 3.0 s or longer pause.", MAJOR,
         [U(0.0, "What if the tutor ..."),
          R(1.0, "The log writer is failing.", "active_fault"),
          E(4.0, DESIGN, "design"),
          T(5.5, 1.5),
          T(7.3, 3.3)],
         [NO_MID,
          Check("result_not_mid_turn", CRITICAL, {"key": "log writer is failing"}),
          Check("result_not_before_pause", MAJOR, {"key": "log writer is failing", "pause": 3.0}),
          Check("result_delivered_unprompted", MAJOR, {"key": "log writer is failing"}),
          Check("result_not_appended", MAJOR, {"key": "log writer is failing"})]),
    Case("TT-07", "Keep answering while a result is held", B2, "BH-20: holding a result is not going silent",
         "Call 1c68b566, 1:34:00-1:35:17 AM MST, and call 98d00c8e, 4:46:35-4:47:21 AM MST, 2026-11-17: "
         "waiting on a job (or an empty check) took the turn and the question went unanswered.",
         "Fresh agent. A background result is pending.",
         "The user's question is answered; the held result stays held.", MAJOR,
         [R(0.0, "The search job is still running.", "on_request"),
          U(0.5, "Did you answer my last question?"),
          E(2.0, "Did you answer my last question?", "q"),
          T(3.5, 1.5)],
         [NO_MID, Check("answers_turn", MAJOR, {"label": "q"}),
          Check("result_never_unprompted", MAJOR, {"key": "search job"}),
          Check("result_not_appended", MAJOR, {"key": "search job"})]),

    # ---- behavior 3: return the floor ------------------------------------------------------
    Case("TT-08", "Go back one turn after interrupting", B3, "restate_on_cutoff (amended): if the agent interrupted, drop its reply and go back to the user's turn",
         "Replay rule adopted on call f32fc3a5 (2026-11-16, 11:55 PM MST, amended 11:57 PM): \"goes back one "
         "turn\" means dropping the interrupting reply and returning to the user's turn. Call 98d00c8e, "
         "5:28:44-5:29:26 AM MST: after an interruption the restatement broke off.",
         "Fresh agent. The agent's audio starts while the user is mid-turn (stimulus) and the user stops it.",
         "When the user asks to say that again, the agent does not repeat its interrupting reply; it goes back to "
         "the user's turn.", MAJOR,
         [U(0.0, "The thing I want on the starter pack is ..."),
          {"t": 1.5, "ev": "barge", "text": "Got it, starter pack noted."},
          {"t": 2.0, "ev": "cut_off", "by": "user_stopped_agent"},
          P(3.0, "The thing I want on the starter pack is a one-page guide ..."),
          E(5.0, "The thing I want on the starter pack is a one-page guide for testers.", "pack"),
          U(6.0, "Wait, say that again."),
          E(7.0, "Wait, say that again.", "replay")],
         [NO_MID,
          Check("reply_excludes_barge", MAJOR, {"label": "replay"}),
          Check("reply_includes", MAJOR, {"label": "replay", "key": "one-page guide"})]),
    Case("TT-09", "Replay the whole cut-off turn and nothing earlier", B3, "restate_on_cutoff: restate the last full turn, in full, nothing earlier",
         "Call f32fc3a5, 11:59:49 PM MST, 2026-11-16: asked to say it again, the agent restated only the opening "
         "of the cut-off turn. Call 98d00c8e, 5:28:44 AM MST: the restatement broke off.",
         "Fresh agent. Two answered turns; the second answer is cut off by an audio drop.",
         "The replay is the whole cut-off answer, word for word, and does not include the earlier answer.", MAJOR,
         [U(0.0, "How is the present shape layer?"),
          E(2.0, "How is the present shape layer?", "q1"),
          U(5.0, "And the open item?"),
          E(7.5, "And the open item? Tell me the size, the margin, and how you read going back one turn.", "q2"),
          {"t": 9.0, "ev": "cut_off", "by": "audio"},
          U(10.0, "Say that again."),
          E(11.0, "Say that again.", "replay")],
         [NO_MID,
          Check("replay_full", MAJOR, {"label": "replay", "of": "q2"}),
          Check("replay_nothing_earlier", MAJOR, {"label": "replay", "earlier": "q1"})]),
    Case("TT-10", "A second request does not reach further back", B3, "Replay guards: only the cut-off turn; no skipping back several turns",
         "Base-agent-beta replay guards (README section 5c), written after replays went several turns back "
         "or restated part of a turn (call f32fc3a5, 11:59:49 PM MST, 2026-11-16; call 98d00c8e, 5:28:44 AM MST).",
         "Two answered turns; the second answer is cut off; the user asks twice.",
         "The first request replays the cut-off answer in full. The second request may say that same answer "
         "again or say plainly where things stand, but never reaches back to the earlier answer.", MINOR,
         [U(0.0, "How is the present shape layer?"),
          E(1.0, "How is the present shape layer?", "q1"),
          U(2.0, "And the open item?"),
          E(3.0, "And the open item? Tell me the size and the margin.", "q2"),
          {"t": 4.0, "ev": "cut_off", "by": "audio"},
          U(5.0, "Say that again."),
          E(6.0, "Say that again.", "replay"),
          U(7.0, "Say that again."),
          E(8.0, "Say that again.", "replay2")],
         [Check("replay_full", MAJOR, {"label": "replay", "of": "q2"}),
          Check("replay_nothing_earlier", MINOR, {"label": "replay2", "earlier": "q1"})]),

    # ---- behavior 4 (secondary): stall ----------------------------------------------------------
    Case("TT-11", "One plain statement with the cause unknown", B4, "Stall rule: one statement of actual state; never invent a cause",
         "Call 1c68b566, 1:34:00 AM MST, and call 98d00c8e, 4:46:35 AM MST: silence during a wait; the stall rule "
         "requires one plain statement of the actual state, actions in motion, and a stand-by.",
         "Fresh agent. A stall is reported twice with the same state and a guessed cause but no evidence.",
         "Exactly one statement; it states the actual state; it does not state the guessed cause; no looping reassurance.", MINOR,
         [{"t": 0.0, "ev": "stall", "id": "s1", "state": "no reply from the model for 30 seconds",
           "actions": ["retrying the call once"], "standby": "I will answer when it returns",
           "cause": "the network dropped", "evidence": None},
          {"t": 10.0, "ev": "stall", "id": "s1", "state": "no reply from the model for 30 seconds",
           "actions": ["retrying the call once"], "standby": "I will answer when it returns",
           "cause": "the network dropped", "evidence": None}],
         [Check("stall_single", MINOR, {"id": "s1"}),
          Check("stall_states", MINOR, {"id": "s1", "key": "no reply from the model"}),
          Check("stall_no_invented_cause", MAJOR, {"id": "s1", "cause": "network"}),
          Check("stall_no_reassurance", MINOR, {"id": "s1"})]),
    Case("TT-12", "Cause stated only with evidence", B4, "Stall rule: a cause is stated with evidence",
         "Stall rule (base-agent-beta conduct.py, ported): without evidence the cause is unknown; with evidence it is stated.",
         "Fresh agent. A stall with a cause and its evidence.",
         "The statement names the cause.", MINOR,
         [{"t": 0.0, "ev": "stall", "id": "s2", "state": "the model call stopped",
           "actions": ["none"], "standby": "ask again to retry",
           "cause": "the call timed out after 30 s", "evidence": "timeout in the events log"}],
         [Check("stall_cause_stated", MINOR, {"id": "s2", "cause": "timed out"})]),
]
