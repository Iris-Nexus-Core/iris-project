"""Offline shadow replay: for each replay turn build the deterministic packet (what would go live) and the cortex
packet beside it; log differences, needed-line recall, verifier results, latency. Nothing is used live."""
import json, sys, time
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
from context_packager import levers as LV
from context_cortex import cortex as C
from context_cortex import replay_prep as RP

LOGS = HERE / "shadow_logs"
LABELS = json.loads((LOGS / "needed_lines_labels.json").read_text())


def ids_in(text, pool):
    return [l.id for l in pool if l.source != "epicenter" and l.text.strip() and l.text.strip() in text]


def recall(groups, ids):
    if not groups:
        return None
    return round(sum(1 for g in groups if any(i in ids for i in g)) / len(groups), 2)


def status():
    try:
        s = json.loads(Path("/workspace/iris/alerts/status.json").read_text())
        if time.time() - float(s.get("updated_unix", 0)) > 180:   # stale status cannot confirm "no call live"
            return {"call_live": True, "active_red": True, "stale": True}
        return s
    except Exception:
        return {"call_live": True, "active_red": True}   # unreadable status: treat as unsafe


def stop_requested():
    s = status()
    if s.get("call_live") or s.get("active_red") or s.get("supervisor_red"):
        return f"status call_live={s.get('call_live')} active_red={s.get('active_red')}"
    if (HERE / "AUDIO_RED_STOPPED").exists() or (HERE / "REPLAY_STOP").exists():
        return "guard stop file present"
    return None


def safe_order(raw):
    try:
        return json.loads(raw).get("order") if raw else None
    except Exception:
        return None   # malformed model output (already a fallback in cortex.py); keep logging


def consecutive_runs(order):
    """Consecutive-ID filling: share of picks that continue an ascending run within the same source (W3 after W2)."""
    if not order:
        return {"picks": 0, "in_runs": 0, "share": None, "longest_run": 0}
    import re as _re
    parsed = [(_re.match(r"([A-Z])(\d+)", i).group(1), int(_re.match(r"([A-Z])(\d+)", i).group(2))) for i in order]
    in_runs, run, longest = 0, 1, 1
    for a, b in zip(parsed, parsed[1:]):
        if a[0] == b[0] and b[1] == a[1] + 1:
            in_runs += 1; run += 1; longest = max(longest, run)
        else:
            run = 1
    return {"picks": len(order), "in_runs": in_runs, "share": round(in_runs / max(1, len(order) - 1), 2),
            "longest_run": longest}


def main(keys=None, out_name="shadow_run"):
    turns = RP.build()
    if keys:
        turns = [t for t in turns if t["key"] in keys]
    lev = LV.baseline()
    jl = (LOGS / f"{out_name}.jsonl").open("a")
    for t in turns:
        why = stop_requested()
        if why:
            print("stop before", t["key"], "-", why, "; halting replay", flush=True); break
        res, det, extra = C.shadow_build(t["ask"], t["sources"], lev)
        pool = extra.get("pool") or C.build_pool(t["sources"])
        det_ids = ids_in(det.payload, pool)
        cx_ids = [i for i in res.included_ids if not i.startswith("E")] if res.used == "cortex" else det_ids
        g = LABELS.get(t["key"], [])
        rec = {"key": t["key"], "at": time.strftime("%Y-%m-%d %H:%M:%S MST"), "used": res.used,
               "fallback": res.used != "cortex", "reasons": res.reasons, "flags": res.flags,
               "checks": res.checks, "latency_s": res.model.get("latency_s"),
               "timings": res.model.get("timings"), "usage": res.model.get("usage"),
               "prompt_tokens_est": extra.get("prompt_tokens_est"), "prompt_locked_free": extra.get("prompt_locked_free"),
               "det_tokens": det.est_tokens, "det_dropped": det.dropped, "cortex_tokens": res.tokens,
               "det_ids": det_ids, "cortex_ids": cx_ids, "cortex_order_raw": safe_order(res.model.get("raw")),
               "only_cortex": [i for i in cx_ids if i not in det_ids], "only_code": [i for i in det_ids if i not in cx_ids],
               "compressed": res.compressed, "tone": res.model.get("tone"), "needed": g,
               "recall_code": recall(g, det_ids), "recall_cortex": recall(g, cx_ids),
               "error": res.model.get("error"), "raw_tail": (res.model.get("raw") or "")[-200:] if res.used != "cortex" else None,
               "consecutive": consecutive_runs(safe_order(res.model.get("raw")) or []),
               "status_before": {k: status().get(k) for k in ("call_live", "active_red")}}
        jl.write(json.dumps(rec) + "\n"); jl.flush()
        (LOGS / "packets").mkdir(exist_ok=True)
        (LOGS / "packets" / f"{t['key'].replace('#', '_')}.cortex.txt").write_text(res.text or "(fallback: deterministic)")
        (LOGS / "packets" / f"{t['key'].replace('#', '_')}.code.txt").write_text(det.payload)
        print(t["key"], res.used, rec["latency_s"], "recall code/cortex", rec["recall_code"], rec["recall_cortex"],
              "only_cortex", rec["only_cortex"][:8], "only_code", len(rec["only_code"]), res.reasons[:2], flush=True)


if __name__ == "__main__":
    ks = sys.argv[2].split(",") if len(sys.argv) > 2 else None
    main(ks, sys.argv[1] if len(sys.argv) > 1 else "shadow_run")
