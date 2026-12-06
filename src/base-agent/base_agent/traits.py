"""Behavior traits as configuration plus enforcement.

Interruption trait (package document 6.1.9):
  - Updates stack, and are delivered when the user asks for them.
  - The only unprompted exception is an active fault.
  - Even an active fault waits for a natural seam; design or contemplative
    conversation raises the bar for what counts as a seam.

Stall rule (from the 11:55 AM MST miss on November 16, 2026):
  - No looping reassurance. One direct statement per stall.
  - The statement gives the actual state, the corrective actions in motion,
    and a stand-by. The agent answers in context when able.
  - Never invent a cause. A cause is stated only with evidence; otherwise the
    cause is "unknown".
"""
import re
from dataclasses import dataclass, field

ON_REQUEST = "on_request"
ACTIVE_FAULT = "active_fault"


@dataclass
class Update:
    text: str
    priority: str = ON_REQUEST


class UpdateQueue:
    def __init__(self, cfg: dict):
        c = cfg["interruption"]
        self.allowed_unprompted = set(c["unprompted_allowed_for"])
        self.seam_pause = float(c["seam_pause_seconds"])
        self.seam_pause_design = float(c["seam_pause_seconds_design_mode"])
        self.markers = [m.lower() for m in c["design_mode_markers"]]
        self._items: list[Update] = []

    def push(self, text: str, priority: str = ON_REQUEST) -> None:
        if priority not in (ON_REQUEST, ACTIVE_FAULT):
            raise ValueError(priority)
        self._items.append(Update(text, priority))

    def pending(self) -> list[Update]:
        return list(self._items)

    def deliver_on_request(self) -> list[Update]:
        """User asked: hand over everything stacked, faults first."""
        out = sorted(self._items, key=lambda u: u.priority != ACTIVE_FAULT)
        self._items.clear()
        return out

    def is_design_mode(self, recent_user_text: str) -> bool:
        t = recent_user_text.lower()
        return any(m in t for m in self.markers)

    def is_seam(self, pause_s: float, user_turn_complete: bool, design_mode: bool) -> bool:
        if not user_turn_complete:
            return False
        need = self.seam_pause_design if design_mode else self.seam_pause
        return pause_s >= need

    def poll_unprompted(self, pause_s: float, user_turn_complete: bool,
                        recent_user_text: str = "") -> list[Update]:
        """Only active faults, and only at a natural seam."""
        design = self.is_design_mode(recent_user_text)
        if not self.is_seam(pause_s, user_turn_complete, design):
            return []
        out = [u for u in self._items if u.priority in self.allowed_unprompted]
        self._items = [u for u in self._items if u not in out]
        return out


@dataclass
class StallState:
    stall_id: str
    statements_sent: int = 0
    last_state: str = ""


class StallRule:
    def __init__(self, cfg: dict):
        c = cfg["stall"]
        self.unknown = c["unknown_cause_text"]
        self.banned = [b.lower() for b in c["banned_reassurance"]]
        self.max_per_stall = int(c["max_statements_per_stall"])
        self._stalls: dict[str, StallState] = {}

    def compose(self, stall_id: str, state: str, corrective_actions: list[str],
                standby: str, cause: str | None = None,
                cause_evidence: str | None = None) -> str | None:
        """Return the one statement for this stall, or None if one was already
        sent and the actual state has not changed (no looping)."""
        st = self._stalls.setdefault(stall_id, StallState(stall_id))
        if st.statements_sent >= self.max_per_stall and state == st.last_state:
            return None
        stated_cause = cause if (cause and cause_evidence) else self.unknown
        actions = "; ".join(corrective_actions) if corrective_actions else "none yet"
        msg = (f"State: {state}. Cause: {stated_cause}. "
               f"Corrective actions: {actions}. Stand-by: {standby}.")
        self.check_statement(msg)
        st.statements_sent += 1
        st.last_state = state
        return msg

    def check_statement(self, text: str) -> None:
        low = text.lower()
        for phrase in self.banned:
            if phrase in low:
                raise ValueError(f"stall statement contains looping reassurance: {phrase!r}")


_SENT = re.compile(r"[.!?]+(?:\s|$)")


def sentence_count(text: str) -> int:
    parts = [p for p in _SENT.split(text.strip()) if p.strip()]
    return len(parts)


def within_reply_length(text: str, cfg: dict) -> bool:
    return sentence_count(text) <= int(cfg["reply_style"]["soft_max_sentences"])
