#!/usr/bin/env python3
"""Between-calls writer (Discoveries item 2, direction 3).

Purpose: let Iris write to her own working files between calls, not only read them, so
that the reaching starts before Drayden picks up the phone.

One run does, in order:
  1. topics index rebuild          -> ai-memory/topics_index.json
  2. memory-weight decay + render  -> ai-memory/memory_weights.json, ai-memory/hot/memory_focus.md
  3. present_shape freshness check (read only; the result goes into the reach notes)
  4. reach notes                   -> ai-memory/hot/reach_notes.md (cap 1,536 bytes; refuses larger)
  5. run record                    -> ai-memory/continuity_runs.jsonl
It writes only through continuity_common.safe_write (allowlist of Iris's working files).
It never writes core identity files, raw transcripts, MANIFEST, SUMMARIES, standing_goals.md
(Drayden's file), present_shape.md or HOT_START (rebuilt only at close-out).

Command (manual; NOT scheduled — a routine needs Drayden's approval):
  python3 /workspace/iris/jobs/continuity/between_calls.py run [--dry-run]
"""
import argparse, json, re, sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuity_common as cc
import topics_index, memory_weight, close_flag

REACH_CAP, RUNS_CAP = 1536, 256 * 1024


def present_freshness():
    """Is present_shape.md newer than the last secured call and the close flag? (read only)"""
    if not cc.PRESENT.exists():
        return {"fresh": False, "why": "present_shape.md is missing"}
    text = cc.PRESENT.read_text(encoding="utf-8")
    m = re.search(r"close-out of call ([0-9a-f]{8})", text)
    names = m.group(1) if m else None
    mtime = datetime.fromtimestamp(cc.PRESENT.stat().st_mtime).astimezone()
    flag = close_flag.load()
    rows = cc.finals()
    last = rows[-1] if rows else None
    why = []
    if flag and names and names != flag["call_id"]:
        why.append(f"it names call {names}, but the last closed call is {flag['call_id']}")
    if last and last["end"] and mtime < last["end"]:
        why.append(f"it was last written {mtime:%Y-%m-%d %I:%M %p} MST, before {last['name']} ended")
    return {"fresh": not why, "names": names, "mtime": cc.iso(mtime), "why": "; ".join(why) or "current",
            "bytes": len(text.encode())}


def goals_status():
    if not cc.GOALS.exists():
        return "standing_goals.md missing"
    t = cc.GOALS.read_text(encoding="utf-8")
    n = len(re.findall(r"^- ", t, re.M))
    draft = "DRAFT" in t.split("\n## ")[0]
    return f"{n} items, {'DRAFT awaiting Drayden' if draft else 'confirmed by Drayden'}"


def open_threads(limit=3):
    blocks = cc.summary_blocks()
    if not blocks:
        return None, []
    b = blocks[-1]
    m = re.search(r"\*\*Open threads:\*\*(.*?)(?:\*\*[A-Z][^*]*:\*\*|\n---|$)", b["text"], re.S)
    items = [topics_index.clip(x, 150) for x in re.split(r"\n\s*-\s+", "\n" + (m.group(1) if m else "")) if x.strip()]
    return b, items[:limit]


def reach_notes(fresh, focus_scored):
    flag = close_flag.load()
    b, threads = open_threads()
    out = ["## REACH NOTES (Iris's own; things to raise next call; rewritten each between-calls run)",
           f"# Written {cc.iso()} by between_calls.py."]
    if flag:
        out.append(f"- Open by naming the gap: call {flag['call_id']} ended {flag['ended_at']}.")
    if not fresh["fresh"]:
        out.append(f"- present_shape.md may be stale: {fresh['why']}.")
    out.append(f"- Standing goals: {goals_status()}.")
    pending = [e["id"] for a, e in focus_scored if "pending" in (e.get("importance_by") or "")]
    if pending:
        out.append(f"- Ask Drayden to confirm or bump seeded importance: {', '.join(pending)}.")
    if b:
        out.append(f"- Open threads from {b['name']}" + (f" ({b['call_id']})" if b["call_id"] else "") + ":")
        out += [f"  - {t}" for t in threads]
    text = "\n".join(out) + "\n"
    while len(text.encode()) > REACH_CAP and len(out) > 3 and out[-1].startswith("  - "):
        out.pop()  # drop the oldest-listed thread lines first, and say so
        text = "\n".join(out + ["  - (more open threads in SUMMARIES.md)"]) + "\n"
    return text


def run(dry=False):
    rec = {"at": cc.iso(), "dry_run": dry, "steps": {}}
    if dry:
        fresh = present_freshness()
        _, scored = memory_weight.render()
        print(reach_notes(fresh, scored))
        print(json.dumps(fresh, indent=1))
        return 0
    k, n = topics_index.build(); rec["steps"]["topics_index"] = f"{k} topics, {n} bytes"
    n, kk = memory_weight.decay(); rec["steps"]["decay"] = f"{kk} entries, {n} bytes"
    n, scored = memory_weight.write_focus(); rec["steps"]["memory_focus"] = f"{n} bytes"
    fresh = present_freshness(); rec["steps"]["present_shape"] = fresh["why"]
    n = cc.safe_write(cc.REACH, reach_notes(fresh, scored), REACH_CAP); rec["steps"]["reach_notes"] = f"{n} bytes"
    cc.safe_append(cc.RUNS, json.dumps(rec, ensure_ascii=False), RUNS_CAP)
    for s, v in rec["steps"].items():
        print(f"{s}: {v}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("run"); s.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    return run(a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
