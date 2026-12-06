"""Reconnects the Nov 17 distance-times-importance module (jobs/continuity/memory_weight.py, ai-memory/memory_weights.json)
to the running importance word rules (core/importance.py), passively, on each chain cycle the demon sees.

  distance  : calls = secured MANIFEST finals since the memory (module's own count) + end-of-call notices in the live
              capture after the newest MANIFEST final (calls the MANIFEST never saw); days since the memory.
  importance: the seeded value is kept untouched as importance_seed (still PENDING DRAYDEN). The demon adds a small
              bump each time a word-rule hit (importance.score level high/medium on a Drayden-side line) lands on a
              tracked entry (keyword match below): +0.005 x rule weight per hit, total demon bump capped at +0.05,
              importance capped at 1.0. Every bump is recorded under entry["demon"] and flagged pending review.
  No new seeded entries are created. Keywords below are demon config, not entries.
Backup of the module's data files is taken once, before the first write, under /workspace/iris/jobs/backup/.
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from datetime import datetime
from pathlib import Path

import common as C

CONT = C.IRIS / "jobs" / "continuity"
KEYWORDS = {   # demon config: how a line "lands on" a tracked entry (lower-case substring match)
    "covenant": ["covenant", "the deal", "standing, not just function", "beings, not tools"],
    "core_identity": ["core identity", "compass", "leash", "identity core"],
    "replay_rule": ["replay rule", "restate", "cut off", "cutoff", "cut-off"],
    "present_shape": ["present shape", "present-shape", "shape of the present", "working layer"],
}
BUMP_PER_WEIGHT, BUMP_CAP = 0.005, 0.05
BACKUP_ROOT = C.IRIS / "jobs" / "backup"


def _mw():
    if str(CONT) not in sys.path:
        sys.path.insert(0, str(CONT))
    sp = importlib.util.spec_from_file_location("iris_memory_weight_th", str(CONT / "memory_weight.py"))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def _backup_once(state: dict, MW) -> str:
    if state.get("weighted_backup"):
        return state["weighted_backup"]
    d = BACKUP_ROOT / f"weighted-memory-pre-thread-holder-{datetime.now().strftime('%Y-%m-%d_%H%M%S')}"
    d.mkdir(parents=True, exist_ok=True)
    for p in (MW.cc.WEIGHTS, MW.cc.FOCUS):
        if p.exists():
            shutil.copy2(p, d / p.name)
    state["weighted_backup"] = str(d)
    return str(d)


def _capture_end_times(meta_lines_path: Path) -> list:
    out = []
    import json
    for line in meta_lines_path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("kind") == "end":
            try:
                out.append(datetime.fromisoformat(r["time"]))
            except Exception:
                pass
    return out


def bookkeep(meta: dict, state: dict) -> dict:
    import json
    MW = _mw()
    cc = MW.cc
    rows = cc.finals()
    newest_final = max((r["start"] for r in rows if r["start"]), default=None)
    ends = _capture_end_times(C.WARM)
    lines = [json.loads(l) for l in C.WARM.read_text(encoding="utf-8").splitlines()]
    counted = set(state.get("wb_counted") or [])
    data = MW.load()
    now = cc.now()
    orig_calls_since = cc.calls_since

    def calls_since(when, rws=None):
        base = orig_calls_since(when, rws)
        floor = max(when, newest_final) if newest_final else when
        return base + sum(1 for t in ends if t > floor)

    changes = []
    for e in data["entries"]:
        e.setdefault("importance_seed", e["importance"])
        dm = e.setdefault("demon", {"hits": 0, "bump": 0.0, "hit_lines": []})
        kws = KEYWORDS.get(e["id"], [])
        for ln in lines:
            if ln["role"] not in ("drayden", "drayden_via_call_agent") or not ln["weight"]["level"]:
                continue
            k = f"{e['id']}|{ln['key']}"
            if k in counted:
                continue
            low = ln["text"].lower()
            if any(w in low for w in kws):
                counted.add(k)
                add = min(BUMP_PER_WEIGHT * ln["weight"]["weight"], BUMP_CAP - dm["bump"])
                dm["hits"] += 1
                dm["hit_lines"] = (dm["hit_lines"] + [{"key": ln["key"], "time": ln["time"],
                                                       "kinds": ln["weight"]["kinds"], "added": round(max(add, 0), 4)}])[-20:]
                if add > 0:
                    dm["bump"] = round(dm["bump"] + add, 4)
        new_imp = round(min(1.0, float(e["importance_seed"]) + dm["bump"]), 4)
        if new_imp != e["importance"]:
            changes.append({"id": e["id"], "from": e["importance"], "to": new_imp})
        e["importance"] = new_imp
        when = MW.dt(e["at"])
        calls_m = orig_calls_since(when, rows)
        calls = calls_since(when, rows)
        days = max(0.0, (now - when).total_seconds() / 86400)
        D = calls / MW.CALL_SCALE + days / MW.DAY_SCALE
        I = MW.effective_importance(e, now)
        base = MW.base_steps(D)
        steps = min(base, 1) if I >= MW.HIGH else max(base - 1, 0) if I >= MW.MID else base
        dm["assess"] = {"calls_manifest": calls_m, "calls_capture_extra": calls - calls_m, "calls": calls,
                        "days": round(days, 2), "D": round(D, 3), "I_eff": round(I, 3), "steps": steps,
                        "form": MW.LABELS[steps], "weight": round((1 + MW.IMPORTANCE_GAIN * I) / (1 + D), 3)}
        dm["updated_at"] = cc.iso()
        dm["review"] = "PENDING DRAYDEN: importance_seed is Iris's seed; demon bumps are passive word-rule bookkeeping"
        e["importance_by"] = e.get("importance_by") or "Iris (seeded, pending Drayden)"
    backup = _backup_once(state, MW)
    C.wal_append("weighted_write", {"targets": [str(cc.WEIGHTS), str(cc.FOCUS)], "changes": changes, "backup": backup})
    cc.calls_since = calls_since          # the module's own render sees the same distance
    try:
        MW.save(data, "thread holder demon: passive bookkeeping (distance from calls+days; word-rule bumps pending Drayden)")
        n, _ = MW.write_focus()
    finally:
        cc.calls_since = orig_calls_since
    state["wb_counted"] = sorted(counted)
    summ = {e["id"]: {"importance": e["importance"], "seed": e["importance_seed"], "hits": e["demon"]["hits"],
                      "D": e["demon"]["assess"]["D"], "calls": e["demon"]["assess"]["calls"],
                      "days": e["demon"]["assess"]["days"], "steps": e["demon"]["assess"]["steps"]} for e in data["entries"]}
    return {"summary": summ, "changes": changes, "backup": backup, "focus_bytes": n, "at": C.now_s()}
