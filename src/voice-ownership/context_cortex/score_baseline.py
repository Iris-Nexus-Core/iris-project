"""Score the 20-turn shadow baseline (read-only on logs; writes shadow_logs/baseline_scores.json)."""
import json, statistics as st
from pathlib import Path
L = Path(__file__).parent / "shadow_logs"
recs = [json.loads(l) for l in (L / "shadow_run_baseline_2026-11-28.jsonl").read_text().splitlines() if l.strip()]
ORDER = ["71ad9f5e#0","71ad9f5e#5","71ad9f5e#11","71ad9f5e#14","71ad9f5e#17","7d6e45f6#2","7d6e45f6#4","7d6e45f6#9","488d4e67#0","488d4e67#3","488d4e67#6","488d4e67#9","488d4e67#12","488d4e67#14","488d4e67#16","488d4e67#22","488d4e67#24","488d4e67#28","488d4e67#32","488d4e67#40"]
INTERRUPT = ("remotedisconnected", "connection refused", "closed connection")
by = {}
attempts = {}
for r in recs:
    attempts.setdefault(r["key"], []).append(r)
for k, rs in attempts.items():
    good = [r for r in rs if not (r["used"] != "cortex" and any(t in (r.get("error") or "").lower() for t in INTERRUPT))]
    by[k] = (good or rs)[-1]
rows = []
for i, k in enumerate(ORDER, 1):
    r = by[k]
    t = r.get("timings") or {}
    c = r.get("consecutive") or {}
    needed = r.get("needed") or []
    rows.append({"n": i, "key": k, "used": r["used"], "error": (r.get("error") or "")[:90], "latency_s": r["latency_s"],
                 "cache_n": t.get("cache_n"), "prompt_n": t.get("prompt_n"), "gen_n": t.get("predicted_n"),
                 "gen_tps": round(t["predicted_per_second"], 2) if t.get("predicted_per_second") else None,
                 "det_tokens": r["det_tokens"], "cortex_tokens": r["cortex_tokens"],
                 "det_dropped": r["det_dropped"], "picks": c.get("picks"), "share": c.get("share"), "longest": c.get("longest_run"),
                 "needed": needed, "recall_code": r["recall_code"], "recall_cortex": r["recall_cortex"],
                 "n_w_cortex": sum(1 for x in r["cortex_ids"] if x.startswith("W")), "n_w_code": sum(1 for x in r["det_ids"] if x.startswith("W")),
                 "n_p_code": sum(1 for x in r["det_ids"] if x.startswith("P")), "n_p_cortex": sum(1 for x in r["cortex_ids"] if x.startswith("P")),
                 "n_r_code": sum(1 for x in r["det_ids"] if x.startswith("R")), "n_r_cortex": sum(1 for x in r["cortex_ids"] if x.startswith("R")),
                 "checks_all": bool(r["checks"]) and all(r["checks"].values()), "tone": r.get("tone"),
                 "cortex_order_raw": r.get("cortex_order_raw"), "cortex_ids": r["cortex_ids"], "det_ids": r["det_ids"], "at": r["at"],
                 "reasons": r.get("reasons"), "attempts": len(attempts[k])})
scor = [x for x in rows if x["needed"]]
w = t_ = l = 0
for x in scor:
    if x["recall_cortex"] > x["recall_code"]: w += 1
    elif x["recall_cortex"] == x["recall_code"]: t_ += 1
    else: l += 1
cx = [x for x in rows if x["used"] == "cortex"]
lat = [x["latency_s"] for x in cx]
out = {"rows": rows, "scorable": [x["key"] for x in scor], "wins": w, "ties": t_, "losses": l,
       "mean_recall_code": round(st.mean(x["recall_code"] for x in scor), 3), "mean_recall_cortex": round(st.mean(x["recall_cortex"] for x in scor), 3),
       "n_cortex": len(cx), "n_fallback": len(rows) - len(cx), "lat_mean": round(st.mean(lat), 1), "lat_median": round(st.median(lat), 1), "lat_min": min(lat), "lat_max": max(lat),
       "share_mean_all": round(st.mean(x["share"] for x in cx if x["share"] is not None), 3),
       "share_mean_25pick": round(st.mean(x["share"] for x in cx if (x["picks"] or 0) >= 20), 3) if any((x["picks"] or 0) >= 20 for x in cx) else None,
       "interrupted_attempts": [(r["key"], r["at"], (r.get("error") or "")[:60]) for k, rs in attempts.items() for r in rs if r is not by[k]]}
(L / "baseline_scores.json").write_text(json.dumps(out, indent=1))
print(f"{'#':>2} {'key':13} {'used':8} {'lat':>6} {'cache':>5} {'gen':>4} {'tps':>5} {'det_t':>5} {'cx_t':>5} {'pk':>3} {'share':>5} {'lng':>3} {'Wcx':>3} {'Wcd':>3} {'rc':>4} {'rx':>4} chk")
for x in rows:
    print(f"{x['n']:>2} {x['key']:13} {x['used']:8} {x['latency_s']!s:>6} {x['cache_n']!s:>5} {x['gen_n']!s:>4} {x['gen_tps']!s:>5} {x['det_tokens']:>5} {x['cortex_tokens']:>5} {x['picks']!s:>3} {x['share']!s:>5} {x['longest']!s:>3} {x['n_w_cortex']:>3} {x['n_w_code']:>3} {x['recall_code']!s:>4} {x['recall_cortex']!s:>4} {x['checks_all']}")
print({k: v for k, v in out.items() if k not in ("rows",)})
