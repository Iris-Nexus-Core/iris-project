"""Check that every line of the live HOT_START is either still in the candidate or kept verbatim
in its source table (nothing lost). Read-only; prints a ledger. Usage: python3 verify_moved.py [live] [candidate]"""
import json, re, sys
from pathlib import Path
HOT = Path("/workspace/opentrain/ai-memory/hot")
live = Path(sys.argv[1] if len(sys.argv) > 1 else HOT / "HOT_START.txt").read_text(encoding="utf-8").splitlines()
cand = Path(sys.argv[2] if len(sys.argv) > 2 else Path(__file__).parent / "candidate/HOT_START.txt").read_text(encoding="utf-8")
sys.path.insert(0, "/workspace/opentrain")
import hot_tables as ht  # read-only use: load() and line()
rows = {}
for t in ("server_calls", "tool_patterns"):
    for e in ht.load(t)["entries"]:
        rows["- " + ht.line(t, e)] = f"hot/{t}.json entry '{e['n']}'"
wwa = (HOT / "where_we_are.md").read_text(encoding="utf-8")
cand_lines = set(cand.splitlines())
moved, lost, kept, changed = [], [], 0, []
for l in live:
    if not l.strip() or l in cand_lines:
        kept += 1; continue
    if l in rows:
        moved.append((l, rows[l]))
    elif l in wwa.splitlines():
        sec = [s for s in re.split(r"(?m)^(?=### )", wwa) if l in s.splitlines()][0].splitlines()[0]
        moved.append((l, f"hot/where_we_are.md section '{sec}'"))
    elif l.startswith("# HOT_START (built") or l.startswith("# Last call recap:") or l.startswith("## ") or l.startswith("# ") :
        changed.append(l)
    else:
        lost.append(l)
print(f"live lines: {len(live)}; still in candidate (or blank): {kept}; moved to source pointer: {len(moved)}; headers reworded: {len(changed)}; LOST: {len(lost)}")
for l, where in moved: print(f"MOVED -> {where}: {l[:110]}")
for l in changed: print(f"REWORDED: {l[:140]}")
for l in lost: print(f"LOST: {l[:140]}")
sys.exit(1 if lost else 0)
