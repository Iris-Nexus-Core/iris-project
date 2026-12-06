#!/usr/bin/env python3
import json, statistics as st
b = json.load(open("data/bench_local.json"))
size = [r for r in b if r["file"].startswith("size_")]
xs = [r["bytes"] for r in size]; ys = [r["total_us_med"] for r in size]
n = len(xs); mx, my = sum(xs)/n, sum(ys)/n
slope = sum((x-mx)*(y-my) for x, y in zip(xs, ys)) / sum((x-mx)**2 for x in xs)
icpt = my - slope*mx
r = sum((x-mx)*(y-my) for x, y in zip(xs, ys)) / (sum((x-mx)**2 for x in xs) * sum((y-my)**2 for y in ys)) ** .5
print(f"size sweep: local read+decode+parse = {icpt:.0f} us + {slope*1000:.2f} us/KB (r={r:.3f}); 15,382 B -> {icpt+slope*15382:.0f} us; 64 KB -> {icpt+slope*65536:.0f} us")
for S in (16384, 65536):
    cx = [r for r in b if r["file"].startswith(f"cx_{S:06d}")]
    v = {r["file"].split("_")[2].split(".")[0]: r["total_us_med"] for r in cx}
    print(f"complexity @ {S} B: " + ", ".join(f"{k} {v[k]:.0f}" for k in sorted(v, key=v.get)) + f" us; max/min = {max(v.values())/min(v.values()):.2f}x; spread {max(v.values())-min(v.values()):.0f} us")
g = [r["gate_ms_med"] for r in b]
print(f"freshness_gate wall time (incl. python start) median {st.median(g):.1f} ms, range {min(g):.1f}-{max(g):.1f} ms over all {len(b)} files")
gaps = json.load(open("data/startup_gaps_all.json"))
