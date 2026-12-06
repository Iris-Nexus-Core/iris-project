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
import os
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
BACKUP_ROOT = Path(os.environ["TH_TEST_MW_DIR"]) / "backup" if os.environ.get("TH_TEST_MW_DIR") else C.IRIS / "jobs" / "backup"


def _mw():
    if str(CONT) not in sys.path:
        sys.path.insert(0, str(CONT))
    sp = importlib.util.spec_from_file_location("iris_memory_weight_th", str(CONT / "memory_weight.py"))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    td = os.environ.get("TH_TEST_MW_DIR")          # tests only: point the module at a temp copy of the map
    if td:
        m.cc.WEIGHTS = Path(td) / "memory_weights.json"
        m.cc.FOCUS = Path(td) / "memory_focus.md"
        m.cc.ALLOW = set(m.cc.ALLOW) | {m.cc.WEIGHTS, m.cc.FOCUS}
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
        try:
            r = json.loads(line)
        except Exception:            # torn last line after a crash; the intake recovery truncates it
            continue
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
    lines = []
    for l in C.WARM.read_text(encoding="utf-8").splitlines():
        try:
            lines.append(json.loads(l))
        except Exception:
            continue
    data = MW.load()
    # idempotency keys live in the map file itself (entry["demon"]["counted_keys"]), so a bump and its key are saved
    # in the same atomic write; state["wb_counted"] is kept as a mirror. First counted wins; replays skip.
    counted = set(state.get("wb_counted") or []) | {f"{e['id']}|{k}" for e in data["entries"]
                                                     for k in (e.get("demon") or {}).get("counted_keys", [])}
    aliases = (C.read_json(C.ALIASES, {}) or {}).get("aliases", {})
    group_of = supersede_groups()          # relay key and its literal call-file turns = one moment (Dec 5 supersede)
    counted_groups = {(k.split("|", 1)[0], group_of[k.split("|", 1)[1]]) for k in counted
                      if k.split("|", 1)[1] in group_of}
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
            if k in counted or (ln["key"] in aliases and f"{e['id']}|{aliases[ln['key']]}" in counted):
                continue
            g = group_of.get(ln["key"])
            if g and (e["id"], g) in counted_groups:   # first counted wins across relay + literal turns
                continue
            low = ln["text"].lower()
            if any(w in low for w in kws):
                counted.add(k)
                if g:
                    counted_groups.add((e["id"], g))
                dm.setdefault("counted_keys", [])
                if ln["key"] not in dm["counted_keys"]:
                    dm["counted_keys"].append(ln["key"])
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


def supersede_groups() -> dict:
    """key -> group id (the relay key) for every superseded relay row and its literal turns (warm/supersedes.json)."""
    sup = (C.read_json(C.SUPERSEDES, {}) or {}).get("supersedes", {}) or {}
    out = {}
    for rk, v in sup.items():
        out[rk] = rk
        for lk in v.get("literal_keys") or []:
            out[lk] = rk
    return out


def candidate_hits(new_lines: list[dict], state: dict) -> list[str]:
    """Cheap per-line check on just the newly landed lines: which would bump a tracked entry (Drayden-side, landing
    level set, keyword match, key not yet counted)."""
    counted = set(state.get("wb_counted") or [])
    out = []
    for ln in new_lines:
        if ln.get("role") not in ("drayden", "drayden_via_call_agent") or not (ln.get("weight") or {}).get("level"):
            continue
        low = ln["text"].lower()
        for eid, kws in KEYWORDS.items():
            if f"{eid}|{ln['key']}" not in counted and any(w in low for w in kws):
                out.append(f"{eid}|{ln['key']}")
    return out


def bookkeep_lines(new_lines: list[dict], state: dict) -> dict | None:
    """Live path: runs only when this tick's new lines would bump an entry, or an end-of-call line landed (distance).
    One map save + focus write per tick, never per line. The same bookkeep() logic (keys, cap 0.05) does the write, so
    the live path and the reconcile pass cannot disagree."""
    hits = candidate_hits(new_lines, state)
    ended = any(ln.get("kind") == "end" for ln in new_lines)
    if not hits and not ended:
        return None
    res = bookkeep(None, state)
    res["trigger"] = {"hits": hits, "call_end": ended}
    return res
