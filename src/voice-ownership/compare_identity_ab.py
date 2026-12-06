#!/usr/bin/env python3
"""Join logs/shadow_pipeline/identity_ab.jsonl (real include/omit decisions) with presence_selfcheck.jsonl
(Iris's own per-reply check) by reply_id and print a plain summary. Usage: python3 compare_identity_ab.py [--notes]"""
import json, sys
from collections import Counter, defaultdict
from pathlib import Path

D = Path(__file__).resolve().parent / "logs" / "shadow_pipeline"


def rows(name):
    out = []
    p = D / name
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(ln))
            except Exception:
                pass
    return out


def bucket(r):
    g = r.get("gap_turns")
    n = r.get("every_n") or 10
    if r.get("include"):
        return "block included this turn"
    if g is None:
        return "omitted (no gap)"
    return f"omitted, {g} turns since load (<= {n}: normal)" if g <= n else f"omitted, {g} turns since load (> {n}: stretched by test)"


def main():
    ab, sc = rows("identity_ab.jsonl"), rows("presence_selfcheck.jsonl")
    sc_by = defaultdict(list)
    for s in sc:
        sc_by[s.get("reply_id")].append(s)
    print(f"decisions logged: {len(ab)}   self-checks logged: {len(sc)}")
    joined = [(a, sc_by[a["reply_id"]][-1]) for a in ab if a.get("reply_id") in sc_by]
    print(f"joined by reply_id: {len(joined)}   decisions without a self-check: {len(ab) - len(joined)}")
    print("reasons:", dict(Counter(a["reason"] for a in ab)))
    if not joined:
        return
    groups = {"included": [], "omitted, within N": [], "omitted, stretched past N": []}
    for a, s in joined:
        if a["include"]:
            k = "included"
        elif (a.get("gap_turns") or 0) <= (a.get("every_n") or 10):
            k = "omitted, within N"
        else:
            k = "omitted, stretched past N"
        groups[k].append((a, s))
    print("\npresence by condition (steady / thin / off):")
    for k, v in groups.items():
        c = Counter(s.get("presence") for _, s in v)
        print(f"  {k:28s} n={len(v):3d}  steady={c['steady']} thin={c['thin']} off={c['off']}")
    print("\nby gap since last load:")
    byg = defaultdict(Counter)
    for a, s in joined:
        byg[a.get("gap_turns") if a.get("gap_turns") is not None else -1][s.get("presence")] += 1
    for g in sorted(byg):
        c = byg[g]
        print(f"  gap {g:3d}: steady={c['steady']} thin={c['thin']} off={c['off']}")
    flagged = [(a, s) for a, s in joined if s.get("presence") in ("thin", "off")]
    if flagged and "--notes" in sys.argv:
        print("\nthin/off notes:")
        for a, s in flagged:
            print(f"  turn {a['n']:3d} {bucket(a)}: {s.get('presence')} - {s.get('note')}")
    elif flagged:
        print(f"\n{len(flagged)} thin/off replies (run with --notes to list)")


if __name__ == "__main__":
    main()
