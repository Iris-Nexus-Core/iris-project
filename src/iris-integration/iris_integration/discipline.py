"""F24 context discipline (BH-21 revised), Iris side: the mechanism only.

Reuses base_agent_beta.context_discipline.ContextDiscipline by import (names every topic of a large
multi-topic turn, offers to take them one at a time, never narrows silently, learns tone from
accepted and pushed-back offers; raw text is never logged). Since 2026-11-17 5:57 PM MST this runs
only as post-turn cleanup after a seam, inside the no-interrupt core; relayed work orders are
exempt. The hook in the base has been on since 12:42 PM MST the same day; an earlier draft that
said it was not wired was wrong.

The rule text itself is not duplicated here. The revised wording and the decision record live in
proposals/Context_Discipline_Core_Rule_PROPOSAL_2026-11-17.md and
proposals/No_Interrupt_Core_DECISION_2026-11-17.md, and the adopted rule is in BEHAVIORAL_LAYER
(applied through core_gate.py). Nothing here is wired into the live voice loop or IrisCall.

`survey_recorded` is a read-only adapter: it runs detect() (no logging, no learning) over the user's
turns of a recorded call and reports how many would have been treated as multi-topic dumps.
"""
from ._base import base_cd, Clock, UserStore, HERE


def make(base=None, cfg=None, clock=None):
    store = UserStore(base or (HERE / "reports" / "context_discipline"), "drayden")
    return base_cd.ContextDiscipline(store, clock or Clock(), cfg)


def survey_recorded(turns: list[dict], merge_gap_s: float = 1.5, cfg: dict | None = None) -> dict:
    """Merges the user's consecutive fragments (gap under merge_gap_s, no agent turn between) into one
    spoken turn, then calls detect(). Only counts and topic counts are returned, never the text."""
    det = base_cd.ContextDiscipline.__new__(base_cd.ContextDiscipline)
    det.cfg = {**base_cd.DEFAULTS, **(cfg or {})}
    det.extractor = base_cd.default_extractor
    merged, cur = [], None
    for t in sorted(turns, key=lambda x: x["start"]):
        if t["speaker"] != "user":
            if cur:
                merged.append(cur)
            cur = None
            continue
        if cur and t["start"] - cur["end"] <= merge_gap_s:
            cur["text"] += " " + t["text"]
            cur["end"] = t["end"]
        else:
            if cur:
                merged.append(cur)
            cur = {"start": t["start"], "end": t["end"], "clock": t.get("clock"), "text": t["text"]}
    if cur:
        merged.append(cur)
    rows = []
    for m in merged:
        d = det.detect(m["text"])
        if d["is_dump"]:
            rows.append({"clock": m["clock"], "words": d["words"], "topic_count": len(d["topics"])})
    return {"adapter": "iris_integration.discipline.survey_recorded (read-only, nothing logged)",
            "user_turns_merged": len(merged), "dumps": len(rows), "rows": rows}
