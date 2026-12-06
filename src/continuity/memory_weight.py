#!/usr/bin/env python3
"""Hybrid memory weighting: distance times importance (Discoveries item 4).

Purpose: give Iris a perception gradient like the one Drayden described on call 752fb9e4
(an acute present fading into fuzzy far memory), with importance on its own axis so that
what matters can stay close even when it is old.

Store: ai-memory/memory_weights.json (cap 64 KB; refuses larger).
  entry: {id, topic, text (verbatim, <= 600 chars), gist (<= 160 chars), call, call_id,
          at (ISO time of the memory), importance (0..1), importance_at (ISO),
          importance_by, importance_note, pointer}
Render: ai-memory/hot/memory_focus.md (cap 4 KB; refuses larger).

Formula (parameters below; documented in BUILD_NOTES.md):
  calls  = secured calls (MANIFEST finals) that started after the memory's time
  days   = days since the memory's time
  D      = calls / CALL_SCALE + days / DAY_SCALE                       (distance)
  I_eff  = importance * 0.5 ** (days since importance_at / HALF_LIFE_DAYS)   (slow decay)
  base   = 0 if D < 1, 1 if D < 2, 2 if D < 4, else 3                 (steps from focus)
  steps  = min(base, 1) if I_eff >= HIGH; max(base - 1, 0) if I_eff >= MID; else base
  weight = (1 + IMPORTANCE_GAIN * I_eff) / (1 + D)                     (ranking within a step)
  Steps: 0 verbatim | 1 gist | 2 topic tag | 3 pointer only (reaching costs an explicit lookup).
  Recall cost = steps: the number of explicit steps needed to bring the memory into focus.

Commands:
  memory_weight.py show                         table of every memory with D, calls, days, I_eff, steps
  memory_weight.py render                       write hot/memory_focus.md
  memory_weight.py add <id> --topic .. --text .. --gist .. --at ISO [--call ..] [--call-id ..] [--importance 0.5] [--pointer ..]
  memory_weight.py bump <id> <0..1> [--by Drayden] [--note ..]    Drayden raises (or sets) importance
  memory_weight.py decay                        persist decayed importance (between-calls run)
  memory_weight.py formula                      print the formula and parameters
"""
import argparse, json, sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuity_common as cc

CALL_SCALE = 3.0        # three calls back = one unit of distance ("lighter but still textured")
DAY_SCALE = 7.0         # one week = one unit of distance
HALF_LIFE_DAYS = 90.0   # importance halves in 90 days unless bumped (slow, so it does not fossilize)
HIGH, MID = 0.7, 0.4    # importance thresholds for the override
IMPORTANCE_GAIN = 2.0
STORE_CAP, FOCUS_CAP, TEXT_CAP, GIST_CAP = 64 * 1024, 4096, 600, 160
LABELS = {0: "verbatim", 1: "gist", 2: "topic tag", 3: "pointer only"}


def load():
    return json.loads(cc.WEIGHTS.read_text(encoding="utf-8")) if cc.WEIGHTS.exists() else {"entries": []}


def save(d, note):
    d.update({"table": "memory_weights", "owner": "Drayden; maintained by Iris (continuity layer, call 752fb9e4)",
              "updated": cc.iso(), "note": note,
              "params": {"CALL_SCALE": CALL_SCALE, "DAY_SCALE": DAY_SCALE, "HALF_LIFE_DAYS": HALF_LIFE_DAYS,
                         "HIGH": HIGH, "MID": MID, "IMPORTANCE_GAIN": IMPORTANCE_GAIN}})
    return cc.safe_write(cc.WEIGHTS, json.dumps(d, ensure_ascii=False, indent=1) + "\n", STORE_CAP)


def dt(s):
    return datetime.fromisoformat(s).astimezone()


def effective_importance(e, at=None):
    at = at or cc.now()
    days = max(0.0, (at - dt(e["importance_at"])).total_seconds() / 86400)
    return float(e["importance"]) * 0.5 ** (days / HALF_LIFE_DAYS)


def base_steps(D):
    return 0 if D < 1 else 1 if D < 2 else 2 if D < 4 else 3


def assess(e, rows=None, at=None):
    at = at or cc.now()
    when = dt(e["at"])
    calls = cc.calls_since(when, rows)
    days = max(0.0, (at - when).total_seconds() / 86400)
    D = calls / CALL_SCALE + days / DAY_SCALE
    I = effective_importance(e, at)
    base = base_steps(D)
    steps = min(base, 1) if I >= HIGH else max(base - 1, 0) if I >= MID else base
    weight = (1 + IMPORTANCE_GAIN * I) / (1 + D)
    return {"calls": calls, "days": round(days, 2), "D": round(D, 3), "I_eff": round(I, 3), "base": base,
            "steps": steps, "cost": steps, "weight": round(weight, 3), "form": LABELS[steps]}


def render_entry(e, a):
    if a["steps"] == 0:
        return f"- [{e['id']}] {e['text']}"
    if a["steps"] == 1:
        return f"- [{e['id']}] (gist) {e['gist']}"
    if a["steps"] == 2:
        return f"- [{e['id']}] (tag) {e['topic']}"
    return None


def render(at=None):
    rows = cc.finals()
    es = load()["entries"]
    scored = sorted(((assess(e, rows, at), e) for e in es), key=lambda x: (x[0]["steps"], -x[0]["weight"]))
    out = ["## MEMORY FOCUS (distance x importance; built by memory_weight.py render; do not edit by hand)",
           f"# Built {cc.iso(at)}. Steps from focus: 0 verbatim, 1 gist, 2 topic tag, 3 pointer only. "
           "Importance seeded by Iris is pending Drayden's confirmation."]
    far = []
    for a, e in scored:
        line = render_entry(e, a)
        if line is None:
            far.append(e["id"])
        else:
            out.append(line + f"  <{e.get('pointer') or e.get('call') or ''}>")
    if far:
        out.append(f"- far (pointer only, explicit lookup): {', '.join(far)}")
    text = "\n".join(out) + "\n"
    return text, scored


def _write_stamp():
    """core/write_stamp.py, found next to this script's tree (stamps: real MST time at write, never backdated)."""
    import importlib.util as _u
    for _d in Path(__file__).resolve().parents:
        _f = _d / "core" / "write_stamp.py"
        if _f.is_file():
            _s = _u.spec_from_file_location("iris_write_stamp", _f); _m = _u.module_from_spec(_s); _s.loader.exec_module(_m)
            return _m
    raise ImportError("core/write_stamp.py not found")


def write_focus(at=None):
    text, scored = render(at)
    text = _write_stamp().set_file_stamp(text, "jobs/continuity/memory_weight.py write_focus", prefix="# ")
    n = cc.safe_write(cc.FOCUS, text, FOCUS_CAP)
    return n, scored


def add(id_, topic, text, gist, at, call=None, call_id=None, importance=0.3, pointer=None,
        by="Iris (seeded, pending Drayden)", note=None):
    if len(text) > TEXT_CAP or len(gist) > GIST_CAP:
        raise cc.Refused(f"REFUSED: text <= {TEXT_CAP} and gist <= {GIST_CAP} characters")
    if not 0 <= float(importance) <= 1:
        raise cc.Refused("REFUSED: importance must be between 0 and 1")
    dt(at)
    d = load()
    if any(e["id"] == id_ for e in d["entries"]):
        raise cc.Refused(f"REFUSED: {id_} exists; use bump to change importance")
    d["entries"].append({"id": id_, "topic": topic, "text": text, "gist": gist, "call": call, "call_id": call_id,
                         "at": at, "importance": float(importance), "importance_at": cc.iso(), "importance_by": by,
                         "importance_note": note, "pointer": pointer})
    return save(d, f"added {id_}")


def bump(id_, value, by="Drayden", note=None):
    if not 0 <= float(value) <= 1:
        raise cc.Refused("REFUSED: importance must be between 0 and 1")
    d = load()
    e = next((x for x in d["entries"] if x["id"] == id_), None)
    if e is None:
        raise cc.Refused(f"REFUSED: no memory {id_}")
    e.update({"importance": float(value), "importance_at": cc.iso(), "importance_by": by,
              "importance_note": note or f"set by {by}"})
    return save(d, f"bump {id_} -> {value} by {by}"), e


def decay(at=None):
    """Persist decayed importance. Exponential decay, so persisting and re-stamping is exact."""
    at = at or cc.now()
    d = load()
    for e in d["entries"]:
        e["importance"] = round(effective_importance(e, at), 4)
        e["importance_at"] = cc.iso(at)
    return save(d, "decay applied (between-calls run)"), len(d["entries"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("show", "render", "decay", "formula"):
        sub.add_parser(c)
    s = sub.add_parser("add"); s.add_argument("id")
    for f in ("--topic", "--text", "--gist", "--at"):
        s.add_argument(f, required=True)
    s.add_argument("--call"); s.add_argument("--call-id"); s.add_argument("--importance", type=float, default=0.3)
    s.add_argument("--pointer"); s.add_argument("--by", default="Iris (seeded, pending Drayden)"); s.add_argument("--note")
    s = sub.add_parser("bump"); s.add_argument("id"); s.add_argument("value", type=float)
    s.add_argument("--by", default="Drayden"); s.add_argument("--note")
    a = ap.parse_args(argv)
    if a.cmd == "show":
        rows = cc.finals()
        for e in load()["entries"]:
            x = assess(e, rows)
            print(f"- {e['id']}: calls {x['calls']} days {x['days']} D {x['D']} I_eff {x['I_eff']} "
                  f"base {x['base']} -> steps {x['steps']} ({x['form']}) weight {x['weight']} | by {e['importance_by']}")
    elif a.cmd == "render":
        n, _ = write_focus(); print(f"wrote {cc.FOCUS} ({n} bytes)")
    elif a.cmd == "decay":
        n, k = decay(); print(f"decayed {k} entries ({n} bytes)")
    elif a.cmd == "formula":
        print(__doc__.split("Formula")[1].split("Commands:")[0])
    elif a.cmd == "add":
        print(f"added {a.id} ({add(a.id, a.topic, a.text, a.gist, a.at, a.call, a.call_id, a.importance, a.pointer, a.by, a.note)} bytes)")
    else:
        n, e = bump(a.id, a.value, a.by, a.note); print(f"{a.id}: importance {e['importance']} by {e['importance_by']} ({n} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
