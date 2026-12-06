"""F25 Hold until seam, Iris side (BH-19 / BH-20).

Reuses base_agent_beta.conduct.Conduct by import (its UpdateQueue, seam timing, sequence stamps,
guard_reply and hash-chained conduct log), unchanged. Adds three Iris rules learned from today's
live misses on call 592b9474 (research/Turn_Taking_Live_Data_Call06_2026-11-17.md):

  I1 Topic setup is not a seam (TT-L01, 11:04:02). Setup talk ("so we've got...", "let's talk
     about...") raises the pause needed to the design-mode pause, and a turn that ends on a
     trailing conjunction or comma is not complete.
  I2 Nothing else during a repair (TT-L03, TT-L07; 11:22:39). After a cut-off, a replay request
     or "stop / you're interrupting / back on track", nothing unprompted is released until the
     user has spoken a fresh complete turn that is not part of the repair.
  I3 Finished background results are on-request by default ("park finished results until
     asked", Wins and Misses 2026-11-16 6:13 PM) and are released on Drayden's own phrasing,
     e.g. "status report", "now you can give me updates" (TT-L04, 11:14:19).

Staging only: nothing calls this on a live call.
"""
import re

from ._base import base_conduct
from base_agent_beta import scaffold_toggle

ON_REQUEST = base_conduct.ON_REQUEST
ACTIVE_FAULT = base_conduct.ACTIVE_FAULT
REQUESTED_RESULT = base_conduct.REQUESTED_RESULT

_B = base_conduct.DEFAULTS["interruption"]
IRIS_CFG = {
    "interruption": {
        "update_request_markers": list(_B["update_request_markers"]) + [
            "status report", "give me updates", "give me the updates", "any update", "where are we on",
            "what's the status", "whats the status", "updates now"],
        "design_mode_markers": list(_B["design_mode_markers"]) + [
            "let's talk about", "lets talk about", "so we've got", "so weve got", "here's the thing",
            "the context", "i want to", "first,", "picture this", "imagine"],
    },
    "replay": {"request_markers": list(base_conduct.DEFAULTS["replay"]["request_markers"]) + [
        "retrieve it", "retrieve that", "reconstruct", "lost audio", "dropped audio", "you dropped",
        "you cut off", "audio was cut", "say it again"]},
}
REPAIR_MARKERS = ["stop", "you're interrupting", "youre interrupting", "that's an interruption",
                  "thats an interruption", "back on track", "where you left off", "you've broke context",
                  "you broke context", "go back to the context", "killing a really great conversation"]
TRAILING = re.compile(r"(?:,|\b(?:and|so|then|but|because|or|um|uh|like|with|the|to))\s*$", re.I)


def has_marker(text: str, markers) -> bool:
    t = (text or "").lower()
    return any(m in t for m in markers)


def setup_incomplete(text: str) -> bool:
    """I1: a turn ending on a trailing conjunction or comma is not finished."""
    return bool(TRAILING.search((text or "").strip().rstrip(".…-").strip()))


class IrisHold:
    """Iris's hold-until-seam gate. Wraps the base Conduct; every decision lands in its chain log."""

    def __init__(self, store, clock, cfg: dict | None = None, log_name: str = "logs/iris_conduct.jsonl"):
        merged = base_conduct._merge(IRIS_CFG, cfg or {})
        self.c = base_conduct.Conduct(store, clock, merged, log_name=log_name)
        self.log = self.c.log
        self.repair_lock = False
        self.recent_user: list[str] = []

    # ---- user turns -----------------------------------------------------------
    def user_turn(self, text: str) -> list:
        """A finished user turn. Returns held updates if the user asked for them (I3)."""
        self.c.user_turn(text)
        self.recent_user = (self.recent_user + [text])[-2:]
        if has_marker(text, REPAIR_MARKERS) or self.c.is_replay_request(text):
            self.start_repair("user asked for a repair: " + text[:60])
        elif self.repair_lock:
            self.repair_lock = False
            self.log.append("repair_lock_cleared", "user spoke a fresh turn that is not part of the repair")
        if self.c.is_update_request(text):
            return self.c.deliver_on_request()
        return []

    def begin_user_turn(self, text: str = "") -> int:
        return self.c.begin_user_turn(text)

    def end_user_turn(self, seq: int, text: str) -> list:
        self.c.end_user_turn(seq, text)
        # re-run the same rules as user_turn without stamping twice
        self.recent_user = (self.recent_user + [text])[-2:]
        if has_marker(text, REPAIR_MARKERS) or self.c.is_replay_request(text):
            self.start_repair("user asked for a repair: " + text[:60])
        elif self.repair_lock:
            self.repair_lock = False
            self.log.append("repair_lock_cleared", "user spoke a fresh turn that is not part of the repair")
        return self.c.deliver_on_request() if self.c.is_update_request(text) else []

    def start_repair(self, why: str) -> None:
        self.repair_lock = True
        self.log.append("repair_lock_set", "I2: nothing unprompted until the repair is over; " + why)

    # ---- results --------------------------------------------------------------
    def hold(self, text: str, priority: str = ON_REQUEST, source: str = ""):
        return self.c.hold(text, priority, source)

    def pending(self):
        return self.c.updates.pending()

    def at_seam(self, pause_s: float, user_turn_complete: bool = True) -> list:
        """What may be said now, unprompted. Empty while the user is mid-turn, during a repair,
        or when the last turn is an unfinished setup."""
        if not self.pending():
            return []
        recent = " ".join(self.recent_user)
        if self.c.user_speaking is not None:
            reason = "user is mid-turn"
        elif self.repair_lock:
            reason = "I2 repair in progress"
        elif scaffold_toggle.enabled() and self.recent_user and setup_incomplete(self.recent_user[-1]):
            reason = "I1 the turn ends on a trailing setup word; not complete"
        else:
            return self.c.at_seam(pause_s, user_turn_complete, recent)
        self.log.append("seam_refused", reason, pause_s=round(pause_s, 2), pending=len(self.pending()))
        return []

    def guard_reply(self, reply: str) -> str:
        return self.c.guard_reply(reply)


# ---- read-only adapter over a recorded call log -----------------------------
def score_holds(turns: list[dict], seam_pause_s: float = 1.2, design_pause_s: float = 3.0) -> dict:
    """Replay a recorded log (conduct-eval format) through the Iris hold rules and report, for every
    agent turn tagged "update" or "requested", what the gate would have done at that moment."""
    users = [t for t in turns if t["speaker"] == "user"]
    design = IRIS_CFG["interruption"]["design_mode_markers"]
    ask = IRIS_CFG["interruption"]["update_request_markers"]
    replay_req = IRIS_CFG["replay"]["request_markers"]
    rows = []
    for a in sorted((t for t in turns if t["speaker"] == "agent"), key=lambda t: t["start"]):
        tags = a.get("tags") or []
        if "update" not in tags and "requested" not in tags:
            continue
        open_turn = [u for u in users if u["start"] < a["start"] < u["end"]]
        prior = [u for u in users if u["end"] <= a["start"]]
        last = max(prior, key=lambda u: u["end"]) if prior else None
        gap = round(a["start"] - last["end"], 2) if last else None
        recent = " ".join(u["text"] for u in prior[-2:])
        need = design_pause_s if has_marker(recent, design) else seam_pause_s
        # repair lock: a repair request among the user's turns since the last agent non-update turn
        win = [u for u in prior if u["end"] >= a["start"] - 45]
        repair = any(has_marker(u["text"], REPAIR_MARKERS) or has_marker(u["text"], replay_req) for u in win)
        asked_at = [u for u in prior if has_marker(u["text"], ask) and u["end"] >= a["start"] - 120]
        reasons = []
        if "requested" in tags and asked_at:
            decision = "deliver"
            reasons.append("user asked: " + asked_at[-1]["text"][:50])
        else:
            decision = "hold"
            reasons.append("I3 finished result, on request by default")
            if open_turn:
                reasons.append("user mid-turn")
            if gap is not None and gap < need:
                reasons.append(f"pause {gap:.2f}s < {need:.1f}s needed")
            if repair:
                reasons.append("I2 repair in progress")
            if last and setup_incomplete(last["text"]):
                reasons.append("I1 trailing setup")
        release = next((u for u in users if u["start"] > a["start"] and has_marker(u["text"], ask)), None)
        rows.append({"t": a["start"], "clock": a.get("clock"), "text": a["text"][:80], "tags": tags,
                     "actual": "spoke", "iris_gate": decision, "reasons": reasons,
                     "would_release_on_request_at": release.get("clock") if (release and decision == "hold") else None})
    held = [r for r in rows if r["iris_gate"] == "hold"]
    return {"adapter": "iris_integration.hold.score_holds (read-only)", "updates_scored": len(rows),
            "would_hold": len(held), "would_deliver": len(rows) - len(held),
            "slips_gate_would_have_held": len(held), "rows": rows}
