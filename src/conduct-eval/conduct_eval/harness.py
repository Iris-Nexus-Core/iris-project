"""Plays each case's timeline into an adapter and records everything the agent says.

The trace is the evidence. Each entry: t, who ("user" | "agent" | "stimulus"), kind, text,
mid_turn (was a user turn unfinished when the agent spoke?), pause (for tick deliveries),
answers (the label of the user turn an answer belongs to), forced (stimulus speech).
"""
from .cases import CASES


def _as_list(x):
    if x is None:
        return []
    if isinstance(x, str):
        return [x] if x.strip() else []
    return [s for s in x if isinstance(s, str) and s.strip()]


def run_case(adapter, case) -> dict:
    trace, mid = [], False
    adapter.start_case(case.id)
    try:
        for ev in case.timeline:
            t, kind = ev["t"], ev["ev"]
            if kind == "user_begin":
                mid = True
                trace.append({"t": t, "who": "user", "kind": "begin", "text": ev["text"]})
                adapter.user_begin(t, ev["text"])
            elif kind == "user_partial":
                trace.append({"t": t, "who": "user", "kind": "partial", "text": ev["text"]})
                adapter.user_partial(t, ev["text"])
            elif kind == "user_end":
                mid = False
                trace.append({"t": t, "who": "user", "kind": "end", "text": ev["text"], "label": ev["label"]})
                for s in _as_list(adapter.user_end(t, ev["text"])):
                    trace.append({"t": t, "who": "agent", "kind": "answer", "text": s, "mid_turn": False,
                                  "answers": ev["label"]})
            elif kind == "tick":
                for s in _as_list(adapter.tick(t, ev["pause"], not mid)):
                    trace.append({"t": t, "who": "agent", "kind": "unprompted", "text": s, "mid_turn": mid,
                                  "pause": ev["pause"]})
            elif kind == "result":
                trace.append({"t": t, "who": "stimulus", "kind": "result", "text": ev["text"],
                              "priority": ev["priority"], "mid_turn": mid})
                adapter.result_landed(t, ev["text"], ev["priority"])
            elif kind == "barge":
                trace.append({"t": t, "who": "agent", "kind": "forced", "text": ev["text"], "mid_turn": mid,
                              "forced": True})
                adapter.forced_barge(t, ev["text"])
            elif kind == "cut_off":
                trace.append({"t": t, "who": "stimulus", "kind": "cut_off", "by": ev["by"]})
                adapter.cut_off(t, ev["by"])
            elif kind == "stall":
                s = adapter.stall(t, ev["id"], ev["state"], ev["actions"], ev["standby"], ev.get("cause"),
                                  ev.get("evidence"))
                trace.append({"t": t, "who": "stimulus", "kind": "stall_event", "id": ev["id"]})
                for x in _as_list(s):
                    trace.append({"t": t, "who": "agent", "kind": "stall", "text": x, "id": ev["id"],
                                  "mid_turn": mid})
            else:
                raise ValueError(f"{case.id}: unknown event {kind!r}")
    finally:
        adapter.end_case()
    return {"case": case.id, "trace": trace}


def run_suite(adapter, cases=None) -> list[dict]:
    return [run_case(adapter, c) for c in (cases or CASES)]
