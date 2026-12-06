#!/usr/bin/env python3
"""Summarize the shadow pipeline log (read-only).

Usage: review.py [--log PATH] [--since 'YYYY-MM-DD HH:MM'] [--call ID] [--last N] [--json]
Reports, per input source: turns, packet size vs cap, monitor flags, where_we_are presence, fast-lane hit rate,
build and end-to-end latency. Pairs each raw_asr turn with the next relay turn within 180 s and compares their
fast-lane key words and hits (raw words vs the relay's paraphrase), and records what Iris actually had
(HOT_START / epicenter hashes) for later comparison.
"""
from __future__ import annotations

import argparse
import json
import statistics as S
import sys
from collections import Counter, defaultdict
from pathlib import Path

LOG = Path(__file__).resolve().parent.parent / "logs/shadow_pipeline/shadow_turns.jsonl"


def load(path: Path, call: str | None = None, since: str | None = None) -> list[dict]:
    out = []
    if not path.exists():
        return out
    for ln in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if call and not str(r.get("turn_id", "")).startswith(call):
            continue
        if since and _iso(r.get("time_mst", "")) < since:
            continue
        out.append(r)
    return out


def _iso(mst: str) -> str:
    from datetime import datetime
    try:
        return datetime.strptime(mst.replace(" MST", ""), "%Y-%m-%d %I:%M:%S %p").strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ""


def _q(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return {"n": len(xs), "min": round(xs[0], 2), "median": round(S.median(xs), 2),
            "p90": round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 2), "max": round(xs[-1], 2)}


def summarize(rows: list[dict]) -> dict:
    by = defaultdict(list)
    for r in rows:
        by[r.get("input_source", "?")].append(r)
    out = {"turns": len(rows), "used_live_any": any(r.get("used_live") for r in rows),
           "transport_any": sorted({str(r.get("transport")) for r in rows}), "by_source": {}}
    for src, rs in by.items():
        flags = Counter(f.split(":")[0] if not f.startswith("fast_lane_miss") else f
                        for r in rs for f in r.get("monitor", {}).get("flags", []))
        sec_tok = defaultdict(list)
        for r in rs:
            for k, v in (r.get("sections") or {}).items():
                sec_tok[k].append(v.get("tokens", 0))
        out["by_source"][src] = {
            "turns": len(rs), "backfill": sum(1 for r in rs if r.get("backfill")),
            "packet_tokens": _q([r.get("packet_tokens") for r in rs]),
            "over_cap": sum(1 for r in rs if not r.get("monitor", {}).get("within_cap", True)),
            "where_we_are_present": sum(1 for r in rs if r.get("monitor", {}).get("where_we_are_present")),
            "flags": dict(flags),
            "fast_lane_hit_turns": sum(1 for r in rs if (r.get("fast_lane") or {}).get("hits")),
            "fast_lane_hits_per_turn": _q([len((r.get("fast_lane") or {}).get("hits") or []) for r in rs]),
            "fast_lane_search_ms": _q([(r.get("fast_lane") or {}).get("search_ms") for r in rs]),
            "build_ms_total": _q([(r.get("timing_ms") or {}).get("total") for r in rs]),
            "latency_s_packet_after_last_final": _q([(r.get("latency_s") or {}).get("packet_ready_after_last_final")
                                                     for r in rs if not r.get("backfill")]),
            "latency_s_packet_after_word_end": _q([(r.get("latency_s") or {}).get("packet_ready_after_word_end")
                                                   for r in rs if not r.get("backfill")]),
            "section_tokens_median": {k: S.median(v) for k, v in sec_tok.items()},
            "hot_start_hashes": len({(r.get("iris_actual") or {}).get("hot_start_sha256") for r in rs}),
        }
    # pair raw words with the relay paraphrase that followed
    raw = [r for r in rows if r.get("input_source") == "raw_asr"]
    rel = [r for r in rows if r.get("input_source") == "relay"]
    pairs = []
    for a in raw:
        nxt = [b for b in rel if 0 <= _relay_unix(b) - a.get("unix", 0) <= 180]
        if not nxt:
            continue
        b = nxt[0]
        ka, kb = set(a["fast_lane"]["keywords"]), set(b["fast_lane"]["keywords"])
        ha = {(h["call"], h["seg"], h["line"]) for h in a["fast_lane"]["hits"]}
        hb = {(h["call"], h["seg"], h["line"]) for h in b["fast_lane"]["hits"]}
        pairs.append({"raw": a["turn_id"], "relay": b["turn_id"], "kw_overlap": len(ka & kb),
                      "raw_kw": len(ka), "relay_kw": len(kb), "hit_overlap": len(ha & hb),
                      "raw_hits": len(ha), "relay_hits": len(hb)})
    out["raw_vs_relay_pairs"] = {"n": len(pairs), "pairs": pairs[-10:]}
    return out


def _relay_unix(r: dict) -> float:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    t = r.get("relay_time")
    try:
        return datetime.strptime(t.replace(" MST", ""), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=ZoneInfo("America/Phoenix")).timestamp()
    except Exception:
        return r.get("unix", 0)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=Path, default=LOG)
    ap.add_argument("--since")
    ap.add_argument("--call")
    ap.add_argument("--last", type=int, default=5)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rows = load(a.log, a.call, a.since)
    s = summarize(rows)
    if a.json:
        print(json.dumps(s, indent=1)); return 0
    print(f"Shadow pipeline review: {s['turns']} turns; used live: {s['used_live_any']}; transports: {s['transport_any']}")
    for src, d in s["by_source"].items():
        print(f"\n[{src}] {d['turns']} turns ({d['backfill']} backfill)")
        for k in ("packet_tokens", "over_cap", "where_we_are_present", "fast_lane_hit_turns", "fast_lane_search_ms",
                  "build_ms_total", "latency_s_packet_after_last_final", "latency_s_packet_after_word_end", "flags",
                  "section_tokens_median"):
            print(f"  {k}: {d[k]}")
    print(f"\nraw vs relay pairs: {s['raw_vs_relay_pairs']['n']}")
    for p in s["raw_vs_relay_pairs"]["pairs"]:
        print("  ", p)
    print(f"\nlast {a.last} turns:")
    for r in rows[-a.last:]:
        m = r.get("monitor", {})
        print(f"  {r['time_mst']} {r['turn_id']} {r['packet_tokens']}/{r['cap_tokens']} tok, "
              f"hits {len(r['fast_lane']['hits'])}, build {r['timing_ms']['total']} ms, flags {m.get('flags')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
