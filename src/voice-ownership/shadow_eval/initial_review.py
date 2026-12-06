#!/usr/bin/env python3
"""Initial review of the logged shadow packets, 2026-12-01 (Drayden, chat t3293u/t3294u).

Scope: every packet of call 77659293 (581) plus a stratified sample of 70 packets from the other calls.
Method per packet: real reads of the packet file, the shadow log row and the transcript (hot cache; live capture and
relay dumps after Nov 28 11:49 PM). 58 packets were also read by hand and scored by Iris (method "read", judgments in
judged_reads_2026-12-01.jsonl); the rest carry the calibrated rule score (method "rule").
Appends one line per packet to observations.jsonl (refuses to run twice) and writes review_stats_2026-12-01.json.
Read-only on everything except those two files.
"""
import json, sys, statistics as S, collections, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import review_lib as L

REVIEW_ID = "initial-2026-12-01"
OBS = L.EVAL / "observations.jsonl"
if OBS.exists() and REVIEW_ID in OBS.read_text():
    sys.exit("already appended (" + REVIEW_ID + "); not running twice")

rows = {}
for ln in open(L.TURNS):
    r = json.loads(ln); rows[r["turn_id"]] = r
sel = json.load(open(L.EVAL / "review_sample_2026-12-01.json"))
judged = {}
for ln in open(L.EVAL / "judged_reads_2026-12-01.jsonl"):
    j = json.loads(ln); judged[j["id"]] = j
ids = list(dict.fromkeys(sel["full_77659293"] + sel["other_rule"] + sel["other_read"]))
tl = L.build_timeline(min(rows[i]["unix"] for i in ids) - 7200, max(rows[i]["unix"] for i in ids) + 600)
idx = L.Index(L.load_hot_cache())
hc_end = max(r["t"] for r in L.load_hot_cache())
now = L.fmt_mst(__import__("time").time())

out, stats_rows = [], []
for i in ids:
    r = rows[i]
    txt = Path(r["packet_file"]).read_text()
    a = L.analyze(r, txt, tl, idx)
    m = a["mechanics"]
    call = L.call_label(r)
    stale_rt = bool(m["rt_call"]) and m["rt_call"] != call
    j = judged.get(i)
    if j:
        method, score, useful, missing, noise_items, note = "read", j["s"], j["u"], j["m"], j["n"], j["note"]
    else:
        method, score = "rule", a["fit_score"]
        useful, missing = a["useful_items"], a["missing_items"]
        noise_items = [f"{n['section']} ({n['tokens']} tok, {n['overlap_words']} words in common with the ask and last turns)" for n in a["noise_items"]]
        note = (f"RULE score. Newest epicenter entry {m['ep_newest_entry_age_s']}s old; recent_turns covers "
                f"{m['rt_call'] or 'n/a'}{' (a different call)' if stale_rt else ''}; "
                f"{sum(n['present'] for n in a['needed'])} of {len(a['needed'])} earlier matching lines present; "
                f"last-six-turns coverage {a['recent_cov']}; fast lane {m['fast_lane_hits']} hit(s)"
                f"{' (' + str(m['fast_lane_miss']) + ')' if m['fast_lane_miss'] else ''}.")
    tt = L.t_of(r)
    rec = {"time": now, "review_id": REVIEW_ID, "reviewer": "Iris", "method": method,
           "turn_id": i, "packet_id": Path(r["packet_file"]).name, "packet_path": r["packet_file"],
           "call_id": call, "call_epicenter": (r.get("call") or {}).get("epicenter_call"),
           "turn_time_mst": L.fmt_mst(tt), "input_source": r["input_source"], "backfill": bool(r.get("backfill")),
           "packet_profile": m["profile"], "reference": "hot_cache" if tt <= hc_end else "live_capture_relays (not independent of the epicenter)",
           "asked": a["asked"], "reply_actual": a["reply_actual"],
           "useful_items": useful, "missing_items": missing, "noise_items": noise_items,
           "fit_score": score, "rule_score": a["fit_score"], "note": note,
           "wanted": "; ".join(missing)[:400], "differed": note,
           "mechanics": {k: m[k] for k in ("tokens", "profile", "dropped", "trimmed", "fast_lane_hits", "fast_lane_miss",
                                             "ep_age_s", "ep_newest_entry_age_s", "anchor_share", "rt_call", "rt_built",
                                             "identity_sha", "guardrails_sha")}}
    out.append(rec)
    stats_rows.append({"id": i, "call": call, "src": r["input_source"], "method": method, "score": score, "rule": a["fit_score"],
                       "backfill": rec["backfill"], "profile": m["profile"], "stale_rt": stale_rt,
                       "ep_newest": m["ep_newest_entry_age_s"], "tokens": m["tokens"],
                       "fast_hits": m["fast_lane_hits"], "fast_miss": m["fast_lane_miss"],
                       "sections": m["sections"], "trimmed": m["trimmed"], "dropped": m["dropped"],
                       "noise": a["noise_items"], "recent_cov": a["recent_cov"],
                       "needed_present": sum(n["present"] for n in a["needed"]), "needed_total": len(a["needed"]),
                       "time": rec["turn_time_mst"], "reference": rec["reference"][:11]})
with OBS.open("a", encoding="utf-8") as fh:
    for rec in out:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
json.dump(stats_rows, open(L.EVAL / "review_stats_2026-12-01.json", "w"))
print("appended", len(out), "observations;", collections.Counter(r["method"] for r in out))
