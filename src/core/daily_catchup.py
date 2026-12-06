#!/usr/bin/env python3
"""Interim daily catch-up file (lightweight; created 2026-11-23 at Drayden's request,
to be replaced by the full backup project after the Nov 24 credit reset).

Purpose: between weekly full backups, collect what has changed in ai-memory since the
newest weekly zip, so that a copy can be kept off this computer (OneDrive) each day.
For a file whose earlier version is a prefix of the current one (append-only logs),
only the newly appended text is included. Other changed text files are included whole
if under 150 KB; larger ones are listed by name. Backups, binaries and secrets are skipped.

Usage: python3 daily_catchup.py   -> prints the output path
"""
import glob, os, re, zipfile, datetime, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))  # Stage 7: project root is core/.. ; Iris project root from paths.py (2026-11-24, code review Stage 2)
from paths import PROJECT_ROOT  # noqa: E402
ROOT = str(PROJECT_ROOT)
MEM = os.path.join(ROOT, "ai-memory")
OUTDIR = os.path.join(MEM, "catchup")
zips = sorted(glob.glob(os.path.join(ROOT, "backups", "Iris_Backup_*.zip")), key=os.path.getmtime)
base = zips[-1]; base_t = os.path.getmtime(base)
z = zipfile.ZipFile(base); names = set(z.namelist())
def old_text(rel):
    for cand in (rel, "ai-memory/" + rel, "opentrain/ai-memory/" + rel):
        if cand in names: return z.read(cand).decode("utf-8", "replace")
    for n in names:
        if n.endswith("ai-memory/" + rel): return z.read(n).decode("utf-8", "replace")
    return None
SKIP = re.compile(r"(\.backup|\.bak|\.prev$|/catchup/|__pycache__|closeout-buffer/|/raw/|\.zip$|\.pyc$)")
parts = []; listed = []
for d, _, fs in os.walk(MEM):
    for f in sorted(fs):
        p = os.path.join(d, f); rel = os.path.relpath(p, MEM)
        if SKIP.search("/" + rel) or os.path.getmtime(p) <= base_t: continue
        if not f.endswith((".md", ".txt", ".json", ".jsonl")): continue
        try: cur = open(p, encoding="utf-8").read()
        except Exception: continue
        if re.search(r"xai-[A-Za-z0-9]{20,}|XAI_API_KEY\s*=", cur): listed.append(rel + " (skipped: secret pattern)"); continue
        old = old_text(rel)
        if old is not None and cur.startswith(old):
            tail = cur[len(old):].strip()
            if tail: parts.append(f"\n\n===== {rel} (appended since weekly backup) =====\n{tail}")
        elif len(cur) < 150_000:
            parts.append(f"\n\n===== {rel} ({'new file' if old is None else 'current full text'}) =====\n{cur}")
        else:
            listed.append(rel + f" ({len(cur)} bytes, changed; in next weekly backup)")
wl = os.path.join(ROOT, "research", "Iris_Build_Wish_List.md")
if os.path.getmtime(wl) > base_t:
    parts.append("\n\n===== research/Iris_Build_Wish_List.md (current full text) =====\n" + open(wl, encoding="utf-8").read())
now = datetime.datetime.now()
head = (f"# Iris daily catch-up, {now:%A, %B %d, %Y, %I:%M %p} MST\n\n"
        f"Changes in ai-memory since the weekly backup {os.path.basename(base)}.\n"
        "Purpose: keep a copy off this computer between weekly backups (interim tool, 2026-11-23).\n")
if listed: head += "\nChanged but not included:\n" + "\n".join("- " + x for x in listed) + "\n"
os.makedirs(OUTDIR, exist_ok=True)
out = os.path.join(OUTDIR, f"Iris_Catchup_{now:%Y-%m-%d_%H%M}.md")
open(out, "w").write(head + "".join(parts) + "\n")
print(out, os.path.getsize(out))
