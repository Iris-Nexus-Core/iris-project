#!/usr/bin/env python3
"""Daily gap check. Lists every voice call id seen in my logs, chat-side records or ledger, and reports for each one
whether the app saved a full call file, whether I logged it live, and whether a call-end record (full or partial) was written."""
import json, re, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # Stage 7: project root is core/.. ; Iris project root from paths.py (2026-11-24, code review Stage 2)
from paths import PROJECT_ROOT  # noqa: E402
base = PROJECT_ROOT; mem = base/"ai-memory"
vc = pathlib.Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls")
files = {p.stem.replace("call-","") for p in vc.glob("call-*.json")}
pat = re.compile(r"call-?([0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?)")
seen = set(); logged = set()
for line in (mem/"AI_Conversation_Log.jsonl").read_text().splitlines():
    for m in pat.findall(line): seen.add(m); logged.add(m[:8])
for m in pat.findall((base/"Call Transcript.txt").read_text()): seen.add(m)
ledger = {}
lp = mem/"calls_ledger.jsonl"
if lp.exists():
    for line in lp.read_text().splitlines():
        r = json.loads(line); ledger[r["callId"][:8]] = r["record"]; seen.add(r["callId"])
ids = {}
for s in seen | files: ids.setdefault(s[:8], s if len(s) > 8 else ids.get(s[:8], s))
for f in files: ids[f[:8]] = f
for short, full in sorted(ids.items()):
    hasfile = any(f.startswith(short) for f in files)
    print(json.dumps({"call": full, "app_file": hasfile, "live_logged": short in logged, "call_end_record": ledger.get(short, "none")}))
