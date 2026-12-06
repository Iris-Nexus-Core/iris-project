#!/usr/bin/env python3
"""Deterministic stratified selection for the 2026-12-01 initial review (read-only). Prints and writes JSON."""
import json, sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import review_lib as L

rows = [json.loads(l) for l in open(L.TURNS)]
by = {}
for r in rows:
    by.setdefault(L.call_label(r), []).append(r)

def even(lst, n):
    if n >= len(lst):
        return list(lst)
    return [lst[int((i + 0.5) * len(lst) / n)] for i in range(n)]

# (rule-reviewed total, of which hand-read)
PLAN = {"bc8fb9dd": (8, 4), "f509a432": (18, 7), "5221603d": (18, 7), "a94b1bfb": (14, 6), "p0009860": (12, 6)}
sel = {"full_77659293": [r["turn_id"] for r in by["77659293"]], "read_77659293": [], "other_rule": [], "other_read": []}
rel = [r for r in by["77659293"] if r["input_source"] == "relay"]
raw = [r for r in by["77659293"] if r["input_source"] == "raw_asr"]
sel["read_77659293"] = [r["turn_id"] for r in even(rel, 8) + even(raw, 20)]
for call, (n_rule, n_read) in PLAN.items():
    lst = by[call]
    pick = even(lst, n_rule)
    sel["other_rule"] += [r["turn_id"] for r in pick]
    sel["other_read"] += [r["turn_id"] for r in even(pick, n_read)]
json.dump(sel, open(L.EVAL / "review_sample_2026-12-01.json", "w"), indent=1)
print({k: len(v) for k, v in sel.items()}, {k: len(v) for k, v in by.items()})
