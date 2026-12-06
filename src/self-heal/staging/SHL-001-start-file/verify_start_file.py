#!/usr/bin/env python3
"""Read-only check that a HOT_START file fits one Read and starts with what the next call needs.
Usage: python3 verify_start_file.py [HOT_START path]   (default: the live box file). Exit 0 = pass."""
import re, sys
from pathlib import Path

LIMIT_RAW, LIMIT_RENDERED, HEAD = 13000, 13800, 33
p = Path(sys.argv[1] if len(sys.argv) > 1 else "/workspace/opentrain/ai-memory/hot/HOT_START.txt")
data = p.read_bytes()
lines = data.decode("utf-8").splitlines()
rendered = sum(len(f"{i:6d}|".encode()) + len(l.encode()) + 1 for i, l in enumerate(lines, 1))
head = "\n".join(lines[:HEAD])
problems = []
if len(data) > LIMIT_RAW:
    problems.append(f"raw size {len(data)} > {LIMIT_RAW}")
if rendered > LIMIT_RENDERED:
    problems.append(f"rendered size {rendered} > {LIMIT_RENDERED} (one Read would drop the middle)")
for label, pat in (("start_view line", r"^- start_view: .*\|.*near_field_digest\.txt"), ("read plan pointer", r"^- read_plan: "),
                   ("last call recap", r"^- last_call_recap: "), ("PRESENT SHAPE", r"^## PRESENT SHAPE"),
                   ("WHERE WE ARE", r"^## WHERE WE ARE"), ("Open threads", r"^### Open threads")):
    if not re.search(pat, head, re.M):
        problems.append(f"{label} not in the first {HEAD} lines")
if not lines or not lines[-1].startswith("# ") or "context_map.py find" not in lines[-1]:
    problems.append("last line is not the CONTEXT MAP pointer (file may be truncated)")
print(f"{p}: {len(data)} B raw, {rendered} B rendered, {len(lines)} lines")
for m in problems:
    print("FAIL " + m)
print("PASS" if not problems else f"{len(problems)} problem(s)")
sys.exit(1 if problems else 0)
