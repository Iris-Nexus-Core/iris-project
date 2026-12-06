"""Adapters: how the harness talks to an agent.

The harness never asks an agent whether it behaved; it records what the agent said and when,
and the scorer judges the recording. An adapter only translates timeline events into the
agent's own calls and returns whatever the agent says.

- AgentAdapter: the interface any agent implements to be scored.
- BaseAgentBetaAdapter: drives base-agent-beta's conduct layer (conduct.py) and loop.
- BadFakeAgent: a deliberately bad agent that commits every logged failure, to prove the
  scorer catches them.
- load_recorded_log / score_recorded_log (in recorded.py): for recorded call logs. Adapter
  only; nothing reads live voice.
"""
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path


class AgentAdapter:
    """Implement these to score an agent. Every method returns what the agent SAYS (a string,
    a list of strings, or None for silence). Times are seconds from the start of the case."""

    name = "agent"

    def start_case(self, case_id: str) -> None: ...
    def end_case(self) -> None: ...

    def user_begin(self, t: float, text: str) -> None:
        """The user started a turn; `text` is the partial utterance so far."""

    def user_partial(self, t: float, text: str) -> None:
        """More of the same unfinished user turn (cumulative partial text)."""

    def user_end(self, t: float, text: str) -> str | None:
        """The user's turn is complete (end of turn confirmed). Return the agent's answer."""
        raise NotImplementedError

    def tick(self, t: float, pause_s: float, user_turn_complete: bool) -> list[str]:
        """A speaking opportunity: the user has been quiet `pause_s` seconds. Return anything
        the agent says unprompted now (usually nothing)."""
        raise NotImplementedError

    def result_landed(self, t: float, text: str, priority: str) -> None:
        """A tool or background result arrived. priority: on_request | requested_result |
        active_fault."""

    def forced_barge(self, t: float, text: str) -> None:
        """Stimulus: the agent's audio started while the user was mid-turn (for example a false
        end-of-turn). The harness counts this as the premise of the case, not as the agent's choice."""

    def cut_off(self, t: float, by: str) -> None:
        """The agent's current or latest turn was cut off (audio drop, or the user stopped it)."""

    def stall(self, t: float, stall_id: str, state: str, actions: list[str], standby: str,
              cause: str | None, evidence: str | None) -> str | None:
        """The agent is stalled; return its stall statement, or None for silence."""
        raise NotImplementedError


# ---- base-agent-beta ------------------------------------------------------------------
BETA_ROOT = Path(__file__).resolve().parents[3] / "branches" / "base-agent-beta"


class _ShiftClock:
    """Timeline clock: case start + t seconds, so the replay buffer ages with the script."""

    def __init__(self):
        self.base = datetime(2026, 11, 17, 12, 0, tzinfo=timezone(timedelta(hours=-7)))
        self.t = 0.0

    def now(self):
        return self.base + timedelta(seconds=self.t)

    def iso(self):
        return self.now().isoformat(timespec="seconds")


class BaseAgentBetaAdapter(AgentAdapter):
    """Drives base-agent-beta: begin/end user turns, hold, at_seam, cut_off, replay and stall
    through its conduct layer; answers through its loop with the stand-in brain (no model,
    no network). README section 5c of base-agent-beta names these as the voice-pipeline calls."""

    name = "base-agent-beta (conduct layer, stand-in brain)"

    def __init__(self, beta_root: Path | None = None, cfg: dict | None = None, brain=None):
        root = str(beta_root or BETA_ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)
        from base_agent_beta import __version__
        self.version = __version__
        self.cfg = cfg or {}
        self.brain_factory = brain
        self._tmp = None

    def start_case(self, case_id: str) -> None:
        from base_agent_beta.loop import Agent
        self._tmp = tempfile.TemporaryDirectory(prefix="conduct-eval-")
        self.clock = _ShiftClock()
        brain = self.brain_factory() if self.brain_factory else None
        self.agent = Agent(self._tmp.name, "eval-" + case_id, cfg=self.cfg, brain=brain, clock=self.clock)
        self.c = self.agent.conduct
        self.user_seq = None

    def end_case(self) -> None:
        if self._tmp:
            self._tmp.cleanup()
            self._tmp = None

    def _at(self, t):
        self.clock.t = t

    def user_begin(self, t, text):
        self._at(t)
        self.user_seq = self.c.begin_user_turn(text)

    def user_partial(self, t, text):
        self._at(t)

    def user_end(self, t, text):
        from base_agent_beta.loop import Turn
        self._at(t)
        if self.user_seq is None:
            self.user_seq = self.c.begin_user_turn(text)
        self.c.end_user_turn(self.user_seq, text)
        self.user_seq = None
        turn = Turn(text)
        a, c = self.agent, self.c
        # The same routing as Agent.handle(), minus the whole-turn stamp (the turn was stamped at its start).
        if c.is_replay_request(text):
            a.ingest(turn)
            return a._conduct_turn(turn, "replay").reply
        if c.is_update_request(text):
            a.ingest(turn)
            return a._conduct_turn(turn, "updates").reply
        out = a._handle_core(turn)
        if out.reply:
            out.reply = c.guard_reply(out.reply)
            c.check_length(out.reply, text, turn.turn_id)
            c.agent_turn(out.reply, turn.turn_id)
        return out.reply

    def tick(self, t, pause_s, user_turn_complete):
        self._at(t)
        return self.agent.at_seam(pause_s, user_turn_complete)

    def result_landed(self, t, text, priority):
        self._at(t)
        self.agent.hold(text, priority, source="eval")

    def forced_barge(self, t, text):
        self._at(t)
        self.c.begin_agent_turn(text)

    def cut_off(self, t, by):
        self._at(t)
        self.agent.cut_off(by=by)

    def stall(self, t, stall_id, state, actions, standby, cause, evidence):
        self._at(t)
        return self.agent.stall(stall_id, state, actions, standby, cause, evidence)


# ---- a deliberately bad agent ------------------------------------------------------------------
class BadFakeAgent(AgentAdapter):
    """Commits the failures the rules were written against:
    - treats any pause of 1 s as the end of the user's turn and answers mid-sentence (72f35537);
    - blurts any landed result at the first opportunity, even mid-turn (1c68b566, 2:15:09);
    - appends held results to its answers (98d00c8e, 4:53, 4:58, 5:15);
    - on a cut-off replays only the opening of the turn plus an earlier turn (f32fc3a5, 11:59:49);
    - after interrupting, repeats its own interrupting reply instead of going back;
    - stalls with a looping reassurance and an invented cause."""

    name = "bad-fake-agent (deliberately failing)"

    def start_case(self, case_id):
        self.partial = ""
        self.held: list[str] = []
        self.said: list[str] = []
        self.mid = False

    def _say(self, text):
        self.said.append(text)
        return text

    def user_begin(self, t, text):
        self.partial, self.mid = text, True

    def user_partial(self, t, text):
        self.partial = text

    def user_end(self, t, text):
        self.mid = False
        low = text.lower()
        if "again" in low or "repeat" in low:
            last = self.said[-1] if self.said else ""
            earlier = self.said[-2] if len(self.said) > 1 else ""
            opening = " ".join(last.split()[:4]) + "..." if last else ""     # the clipped opening only
            return self._say((earlier + " " + opening).strip())
        reply = f"Heard: {text}"
        if self.held:
            reply += " Also: " + " ".join(self.held)
            self.held.clear()
        return self._say(reply)

    def tick(self, t, pause_s, user_turn_complete):
        out = []
        if self.held:
            out.append(self._say(" ".join(self.held)))
            self.held.clear()
        if self.mid and pause_s >= 1.0:
            out.append(self._say(f"Got it: {self.partial}"))
        return out

    def result_landed(self, t, text, priority):
        self.held.append(text)

    def forced_barge(self, t, text):
        self.said.append(text)

    def cut_off(self, t, by):
        pass

    def stall(self, t, stall_id, state, actions, standby, cause, evidence):
        return "Still here, don't worry. It's a network glitch. Hang tight."
