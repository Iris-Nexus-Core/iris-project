"""Append hand-read judgments (stdin: JSON lines {id,s,u,m,n,note}) to judged_reads_2026-12-01.jsonl."""
import sys, json
out = open(__import__("pathlib").Path(__file__).parent / "judged_reads_2026-12-01.jsonl", "a")
for ln in sys.stdin:
    ln = ln.strip()
    if ln:
        json.loads(ln); out.write(ln + "\n")
