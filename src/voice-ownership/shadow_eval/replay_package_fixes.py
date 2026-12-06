#!/usr/bin/env python3
"""Replay logged packets through the NEW builder and re-score them with the SAME rule scorer (review_lib.analyze).
2026-12-01, Drayden t3307s. Read-only: nothing is written except the output files named below.

before = the packet as it was logged (legacy layout for 77659293).
after  = the new builder (v2 layout + live tail + current-call raw turns + fresh/resolved epicenter + new fast lane) fed
         the same pinned and epicenter text the logged packet carried, the hot-cache speech before the ask as the "raw
         speech" source (call 77659293 predates the raw-speech log), and live-capture relays/replies before the ask.
         Hits and speech at or after the ask start are never visible (no future leak).
Variants (so the effect of each piece is visible):
  v2_plain   v2 layout, none of the four fixes
  after      all four fixes
  after_notail  as `after`, but the scorer gets no credit for text that only the live tail carries
Usage: replay_package_fixes.py CALL [--limit N] [--out FILE]
"""
import argparse, json, sys, copy, re, statistics as S, collections, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent)); sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, "/workspace/iris/core")
import review_lib as L
from context_packager import live_context as LC, levers as LV
import importlib.util
sp = importlib.util.spec_from_file_location("sw", str(Path(__file__).parent.parent / "shadow_pipeline/shadow_watcher.py"))
SW = importlib.util.module_from_spec(sp); sp.loader.exec_module(SW)
import briefing_builder as BB

ap = argparse.ArgumentParser(); ap.add_argument("call"); ap.add_argument("--limit", type=int, default=0)
ap.add_argument("--out", default=str(L.EVAL / "replay_results_2026-12-01.jsonl")); ap.add_argument("--ids", default="")
a = ap.parse_args()

rows = [json.loads(l) for l in open(L.TURNS)]
rows = [r for r in rows if L.call_label(r) == a.call]
if a.ids:
    want = set(a.ids.split(",")); rows = [r for r in rows if r["turn_id"] in want]
if a.limit:
    rows = rows[: a.limit]
t0 = min(L.t_of(r) for r in rows) - 600; t1 = max(r["unix"] for r in rows) + 300
days = sorted({time.strftime("%Y-%m-%d", time.localtime(t)) for t in (t0 - 86400, t0, t1)})
tl = L.build_timeline(t0, t1, hot_days=tuple(days)); idx = L.Index(tl)
speech = [LC.Speech(r["t"], r["who"], r["text"]) for r in tl if r.get("src") == "hot_cache" and r["who"] in ("Drayden", "Iris")]
items = LC.load_live_items(days)
call_start = min(r["unix"] for r in rows) - 120
disk = BB.load_sources()
lev_new = LV.active_levers()
lev_plain = copy.deepcopy(lev_new); lev_plain.get("active_turn_extras", {}).pop("live_tail", None); lev_plain["live_context"] = {"enabled": False}
TAIL_ONLY = re.compile(r"^--- live_tail ---.*?(?=^--- |\Z)", re.S | re.M)


def sec_text(txt, name):
    return L.split_packet(txt).get(name, "")


def strip(txt, names):
    secs = L.split_packet(txt)
    return "\n".join(f"--- {k} ---\n{v}" for k, v in secs.items() if k not in names and k != "_head")


def row_for(r, rep):
    q = dict(r)
    for k in ("sections", "dropped", "packet_tokens", "cap_tokens", "fast_lane", "monitor"):
        q[k] = rep[k]
    return q


def build(r, lev, live):
    txt = Path(r["packet_file"]).read_text()
    secs = L.split_packet(txt)
    src = dict(disk)
    src["pinned"] = secs.get("pinned", "").strip()
    src["epicenter"] = secs.get("epicenter", "").strip()
    src["recent_raw"] = "\n".join(l for l in (secs.get("recent_turns", "") or secs.get("recent_raw", "")).splitlines())
    src["live_tail"] = ""
    ask = L.ask_start(r)
    lv = copy.deepcopy(lev)
    SW.fast_lane  # noqa
    pkt, rep = SW.build_shadow_packet(r.get("turn_text") or "", r.get("query_text"), sources=src, levers=lv,
                                      live=dict(live, ask_t=ask, fast_before=ask) if live is not None else {"fast_before": ask, "ask_t": ask})
    return pkt, rep


out, t_start = [], time.time()
with open(a.out, "w") as fo:
    for r in rows:
        before_txt = Path(r["packet_file"]).read_text()
        res = {"turn_id": r["turn_id"], "time": r["time_mst"], "source": r["input_source"], "backfill": bool(r.get("backfill"))}
        ab = L.analyze(r, strip(before_txt, ("main_thread", "main_thread_end")), tl, idx)
        res["before"] = {"fit": ab["fit_score"], "ep_age": ab["mechanics"]["ep_newest_entry_age_s"], "recent_cov": ab["recent_cov"],
                         "needed": [sum(n["present"] for n in ab["needed"]), len(ab["needed"])], "tokens": r["packet_tokens"],
                         "fast_hits": len((r.get("fast_lane") or {}).get("hits") or []), "profile": ab["mechanics"]["profile"]}
        live = {"speech": [s for s in speech if s.t < L.ask_start(r)], "items": items, "call_start": call_start}
        for name, lev, lv_live in (("v2_plain", lev_plain, None), ("after", lev_new, live)):
            pkt, rep = build(r, lev, lv_live)
            txt = pkt.payload
            aa = L.analyze(row_for(r, rep), strip(txt, ("main_thread", "main_thread_end")), tl, idx)
            d = {"fit": aa["fit_score"], "ep_age": aa["mechanics"]["ep_newest_entry_age_s"], "recent_cov": aa["recent_cov"],
                 "needed": [sum(n["present"] for n in aa["needed"]), len(aa["needed"])], "tokens": rep["packet_tokens"],
                 "cap": rep["cap_tokens"], "within_cap": rep["packet_tokens"] <= rep["cap_tokens"],
                 "fast_hits": len(rep["fast_lane"]["hits"]), "fast_miss": rep["fast_lane"].get("miss_reason"),
                 "dropped": rep["dropped"], "sections": {k: v["tokens"] for k, v in rep["sections"].items()},
                 "live": rep.get("live_context"), "guardrails_ok": rep["monitor"]["guardrails_ok"],
                 "identity_sha": aa["mechanics"]["identity_sha"], "guardrails_sha": aa["mechanics"]["guardrails_sha"]}
            if name == "after":
                nt = strip(txt, ("main_thread", "main_thread_end", "live_tail"))
                an = L.analyze(row_for(r, rep), nt, tl, idx)
                d["fit_notail"] = an["fit_score"]; d["recent_cov_notail"] = an["recent_cov"]
                d["needed_notail"] = [sum(n["present"] for n in an["needed"]), len(an["needed"])]
                res["after_text_file"] = None
            res[name] = d
            if name == "after":
                res["_after_payload"] = txt if a.limit and a.limit <= 5 or a.ids else None
        fo.write(json.dumps({k: v for k, v in res.items() if not k.startswith("_")}) + "\n")
        out.append(res)
        if a.ids:
            Path(L.EVAL / "replay_payloads").mkdir(exist_ok=True)
            (L.EVAL / "replay_payloads" / (r["turn_id"].replace("#", "_") + ".txt")).write_text(res["_after_payload"] or "")
print("replayed", len(out), "in", round(time.time() - t_start), "s ->", a.out)
