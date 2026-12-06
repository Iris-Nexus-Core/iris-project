"""F26 stall rule statement and the arrival-window idea (P6), Iris side.

Statement rule reused by import from base_agent_beta.conduct.StallRule, unchanged: one plain
statement per stall (state, cause, corrective actions, stand-by), cause "unknown" without evidence,
a repeat with no change of state is suppressed, reassurance phrases are refused.

Arrival window (Drayden, call 592b9474, 11:17 to 11:20 AM): a long job gets a rough window so the
open loop has an edge. The audit's tension is resolved this way: a window is allowed only when it
carries a real estimate with a stated basis; a bare "still working" or "still here" is refused,
and each job gets at most one window per state change (no heartbeat loop).

The PC runner (jobs/base-agent/stall_rule.py, staged) is not touched; deploying it is in the
deployment proposal. RULE_TEXT is the wording proposed for a loaded file (core-gate proposal).
"""
from ._base import base_conduct
from base_agent_beta import scaffold_toggle

RULE_TEXT = ("Stall rule: when I stall, I say one plain statement: the actual state, the cause only if "
             "I have evidence (otherwise 'unknown'), what I am doing about it, and that I am standing by. "
             "I do not repeat it unless the state changes, and I never use reassurance in place of a state. "
             "For a long job, I may give one rough arrival window with its basis; never a bare 'still working'.")


class IrisStall:
    def __init__(self, cfg: dict | None = None):
        self.rule = base_conduct.StallRule(base_conduct._merge(base_conduct.DEFAULTS, cfg or {}))
        self._windows: dict[str, str] = {}

    def statement(self, stall_id, state, actions, standby, cause=None, evidence=None):
        return self.rule.compose(stall_id, state, actions, standby, cause, evidence)

    def arrival_window(self, job: str, state: str, low_min: float | None, high_min: float | None,
                       basis: str | None) -> str | None:
        """One window per job per state. Refuses without an estimate and a basis."""
        if not scaffold_toggle.enabled():
            return None  # anti-interruption scaffold off
        if low_min is None or high_min is None or not basis:
            raise ValueError("an arrival window needs a low and high estimate and a stated basis; "
                             "a bare 'still working' is not allowed")
        if low_min < 0 or high_min < low_min:
            raise ValueError("estimate must be 0 <= low <= high")
        if self._windows.get(job) == state:
            return None
        lo, hi = round(low_min), round(high_min)
        span = f"about {lo} minutes" if lo == hi else f"about {lo} to {hi} minutes"
        msg = f"{job}: {state}. Rough window: {span}, based on {basis}."
        self.rule.check_statement(msg)
        self._windows[job] = state
        return msg


def estimate_from_history(durations_min: list[float]) -> tuple[float, float] | None:
    """A rough window from past runs of the same job: (min, max) of the last five. None if no history."""
    d = [x for x in durations_min if x and x > 0][-5:]
    return (min(d), max(d)) if d else None
