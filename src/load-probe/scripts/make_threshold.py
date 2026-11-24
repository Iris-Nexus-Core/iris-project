#!/usr/bin/env python3
"""Files with an exact Read-formatted size (6-digit line number + '|' + line + newline), built from the live
HOT_START prefix plus ASCII padding on one probe line, to pin the Read display threshold."""
import sys
from pathlib import Path
L = Path("/workspace/iris/ai-memory/hot/HOT_START.txt").read_text(encoding="utf-8").splitlines()
SB = Path("/workspace/iris/jobs/load-probe/sandbox")
def fmt(ls): return sum(len(f"{i+1:6d}|".encode()) + len(l.encode()) + 1 for i, l in enumerate(ls))
for tgt in map(int, sys.argv[1:]):
    ls = []
    for l in L[:int(__import__("os").environ.get("NL", "99"))]:
        ls.append(l)
    sent = f"# END_OF_HOT_START sentinel fmt={tgt} variant=threshold"
    pad = "- probe_pad: "
    base = fmt(ls + [pad, sent])
    ls = ls + [pad + "x" * (tgt - base), sent]
    p = SB / f"thr_fmt_{tgt:06d}.txt"; p.write_text("\n".join(ls) + "\n", encoding="utf-8")
    print(p.name, p.stat().st_size, len(ls), fmt(ls))
