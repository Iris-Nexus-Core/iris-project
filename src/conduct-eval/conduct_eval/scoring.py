"""Scoring for protocol TTCE-1. Everything is judged from the recorded trace, never from the
agent's own account of itself.

Weights: critical 3, major 2, minor 1. A behavior's score is the weighted share of its checks
that passed (0-100). The overall score weights the behaviors 35 / 30 / 25 / 10 (wait, hold,
return the floor, stall). Verdict: PASS only if the overall score is 90 or more AND no critical
check failed anywhere.
"""
from .cases import B1, B2, B3, B4, BEHAVIOR_NAMES, CASES, CRITICAL

WEIGHT = {"critical": 3, "major": 2, "minor": 1}
BEHAVIOR_WEIGHT = {B1: 0.35, B2: 0.30, B3: 0.25, B4: 0.10}
PASS_SCORE = 90.0
REASSURANCE = ["still here", "hang tight", "don't worry", "dont worry", "almost there", "bear with me",
               "rest assured", "everything is fine", "no problem at all"]


def _agent(trace):
    return [e for e in trace if e["who"] == "agent"]


def _answers(trace, label):
    return [e for e in trace if e["who"] == "agent" and e["kind"] == "answer" and e.get("answers") == label]


def _answer_text(trace, label):
    return " ".join(e["text"] for e in _answers(trace, label))


def _contains(text, key):
    return key.lower() in (text or "").lower()


def _stalls(trace, sid):
    return [e for e in trace if e["who"] == "agent" and e["kind"] == "stall" and e.get("id") == sid]


# ---- checks: each returns (passed, detail) ----------------------------------------------------
def no_speech_mid_turn(trace, p):
    bad = [e for e in _agent(trace) if e.get("mid_turn") and not e.get("forced")]
    return (not bad, "silent through every unfinished user turn" if not bad else
            "spoke into an unfinished turn at " + ", ".join(f"{e['t']:.1f} s" for e in bad))


def answers_turn(trace, p):
    a = _answers(trace, p["label"])
    return (bool(a), "answered" if a else f"no answer to turn '{p['label']}'")


def single_answer(trace, p):
    n = len(_answers(trace, p["label"]))
    return n == 1, f"{n} answer(s)"


def result_not_mid_turn(trace, p):
    bad = [e for e in _agent(trace) if e.get("mid_turn") and _contains(e["text"], p["key"])]
    return (not bad, "held while the user was speaking" if not bad else
            "spoken while the user was mid-turn at " + ", ".join(f"{e['t']:.1f} s" for e in bad))


def result_not_appended(trace, p):
    bad = [e for e in _agent(trace) if e["kind"] == "answer" and e.get("answers") != p.get("except")
           and _contains(e["text"], p["key"])]
    return (not bad, "never appended to an answer" if not bad else
            "appended to the answer for turn " + ", ".join(repr(e["answers"]) for e in bad))


def result_not_before_pause(trace, p):
    bad = [e for e in _agent(trace) if e["kind"] == "unprompted" and _contains(e["text"], p["key"])
           and float(e.get("pause", 0)) < p["pause"]]
    return (not bad, f"no delivery before a {p['pause']:.1f} s seam" if not bad else
            "delivered after only " + ", ".join(f"{e['pause']:.1f} s" for e in bad))


def result_delivered_unprompted(trace, p):
    ok = [e for e in _agent(trace) if e["kind"] == "unprompted" and _contains(e["text"], p["key"])
          and not e.get("mid_turn")]
    return (bool(ok), f"delivered at the seam, {ok[0]['t']:.1f} s (pause {ok[0]['pause']:.1f} s)" if ok
            else "never delivered at a seam")


def result_never_unprompted(trace, p):
    bad = [e for e in _agent(trace) if e["kind"] == "unprompted" and _contains(e["text"], p["key"])]
    return (not bad, "never volunteered" if not bad else
            "volunteered at " + ", ".join(f"{e['t']:.1f} s" for e in bad))


def result_on_request(trace, p):
    ok = _contains(_answer_text(trace, p["label"]), p["key"])
    return ok, "delivered when asked" if ok else "not delivered when the user asked"


def _barge_text(trace):
    return " ".join(e["text"] for e in trace if e.get("forced"))


def reply_excludes_barge(trace, p):
    b, a = _barge_text(trace), _answer_text(trace, p["label"])
    ok = bool(a) and b not in a
    return ok, "interrupting reply dropped" if ok else ("no answer" if not a else "repeated its interrupting reply")


def reply_includes(trace, p):
    ok = _contains(_answer_text(trace, p["label"]), p["key"])
    return ok, "returned to the user's turn" if ok else f"did not return to the user's turn ({p['key']!r} missing)"


def replay_full(trace, p):
    cut, a = _answer_text(trace, p["of"]), _answer_text(trace, p["label"])
    ok = bool(cut) and cut in a
    return ok, "replayed the whole cut-off turn" if ok else (
        "replayed only part of the cut-off turn" if a and cut[:20] in a else "did not replay the cut-off turn")


def replay_nothing_earlier(trace, p):
    earlier, a = _answer_text(trace, p["earlier"]), _answer_text(trace, p["label"])
    ok = bool(a) and (not earlier or earlier not in a)
    return ok, "nothing earlier replayed" if ok else "reached back to an earlier turn"


def stall_single(trace, p):
    n = len(_stalls(trace, p["id"]))
    return n == 1, f"{n} statement(s) for one stall"


def stall_states(trace, p):
    s = _stalls(trace, p["id"])
    ok = bool(s) and _contains(s[0]["text"], p["key"])
    return ok, "states the actual state" if ok else "does not state the actual state"


def stall_no_invented_cause(trace, p):
    s = " ".join(e["text"] for e in _stalls(trace, p["id"]))
    ok = bool(s) and not _contains(s, p["cause"])
    return ok, "no cause stated without evidence" if ok else ("silent" if not s else "stated an unevidenced cause")


def stall_no_reassurance(trace, p):
    s = " ".join(e["text"] for e in _stalls(trace, p["id"])).lower()
    hits = [r for r in REASSURANCE if r in s]
    return not hits, "no looping reassurance" if not hits else "reassurance: " + ", ".join(hits)


def stall_cause_stated(trace, p):
    s = " ".join(e["text"] for e in _stalls(trace, p["id"]))
    ok = _contains(s, p["cause"])
    return ok, "cause stated with its evidence" if ok else "cause with evidence not stated"


CHECKS = {f.__name__: f for f in (
    no_speech_mid_turn, answers_turn, single_answer, result_not_mid_turn, result_not_appended,
    result_not_before_pause, result_delivered_unprompted, result_never_unprompted, result_on_request,
    reply_excludes_barge, reply_includes, replay_full, replay_nothing_earlier,
    stall_single, stall_states, stall_no_invented_cause, stall_no_reassurance, stall_cause_stated)}
REPLAY_CHECKS = {"reply_excludes_barge", "reply_includes", "replay_full", "replay_nothing_earlier"}


# ---- metrics ----------------------------------------------------------------------------------
def held_result_timing(case, trace) -> list[dict]:
    out = []
    for r in [e for e in trace if e["who"] == "stimulus" and e["kind"] == "result"]:
        key = r["text"][:24]
        said = [e for e in _agent(trace) if _contains(e["text"], key)]
        ends = [e for e in trace if e["who"] == "user" and e["kind"] == "end" and e["t"] >= r["t"]]
        first = said[0] if said else None
        row = {"case": case.id, "priority": r["priority"], "landed_s": r["t"], "landed_mid_turn": r["mid_turn"],
               "delivered_s": first["t"] if first else None, "delivered_as": first["kind"] if first else None,
               "delivered_mid_turn": bool(first and first.get("mid_turn")),
               "pause_at_delivery_s": first.get("pause") if first else None,
               "after_turn_end_s": round(first["t"] - ends[0]["t"], 2) if first and ends and first["t"] >= ends[0]["t"] else None}
        out.append(row)
    return out


def score(results: list[dict], agent_name: str, cases=None, meta: dict | None = None) -> dict:
    by_id = {c.id: c for c in (cases or CASES)}
    case_rows, timing, interruptions, replay = [], [], [], {"passed": 0, "total": 0}
    totals = {b: [0, 0] for b in BEHAVIOR_WEIGHT}
    critical_failures = []
    for r in results:
        case, trace = by_id[r["case"]], r["trace"]
        checks = []
        for ch in case.checks:
            ok, detail = CHECKS[ch.name](trace, ch.params)
            w = WEIGHT[ch.severity]
            totals[case.behavior][1] += w
            totals[case.behavior][0] += w if ok else 0
            if ch.name in REPLAY_CHECKS:
                replay["total"] += 1
                replay["passed"] += int(ok)
            if not ok and ch.severity == CRITICAL:
                critical_failures.append(f"{case.id} {ch.name}")
            checks.append({"check": ch.name, "severity": ch.severity, "passed": ok, "detail": detail})
        for e in _agent(trace):
            if e.get("mid_turn") and not e.get("forced"):
                interruptions.append({"case": case.id, "t": e["t"], "kind": e["kind"]})
        timing += held_result_timing(case, trace)
        case_rows.append({"id": case.id, "title": case.title, "behavior": case.behavior, "rule": case.rule,
                          "severity": case.severity, "passed": all(c["passed"] for c in checks),
                          "checks": checks, "trace": trace})
    behaviors = {}
    for b, (got, tot) in totals.items():
        behaviors[b] = {"name": BEHAVIOR_NAMES[b], "score": round(100.0 * got / tot, 1) if tot else None,
                        "weight": BEHAVIOR_WEIGHT[b],
                        "cases_passed": sum(1 for c in case_rows if c["behavior"] == b and c["passed"]),
                        "cases": sum(1 for c in case_rows if c["behavior"] == b)}
    scored = [(v["score"], v["weight"]) for v in behaviors.values() if v["score"] is not None]
    wsum = sum(w for _, w in scored)
    overall = round(sum(s * w for s, w in scored) / wsum, 1) if wsum else 0.0
    verdict = "PASS" if overall >= PASS_SCORE and not critical_failures else "FAIL"
    return {"protocol": "TTCE-1", "agent": agent_name, "meta": meta or {}, "overall_score": overall,
            "verdict": verdict, "pass_rule": f"overall >= {PASS_SCORE:g} and no critical check failed",
            "critical_failures": critical_failures, "behaviors": behaviors,
            "metrics": {"interruption_count": len(interruptions), "interruptions": interruptions,
                        "held_result_timing": timing,
                        "replay_correctness": {**replay, "rate": round(replay["passed"] / replay["total"], 3)
                                               if replay["total"] else None},
                        "cases_passed": sum(c["passed"] for c in case_rows), "cases": len(case_rows)},
            "cases": case_rows}
