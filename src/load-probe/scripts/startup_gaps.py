#!/usr/bin/env python3
"""Real call-start timing from capture sidecars (turns.jsonl). Read-only."""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import json, glob, re, os, sys
from datetime import datetime
SIDE = f"{PROJECT_ROOT}/ai-memory/transcripts/incoming"
LOADWORDS = re.compile(r"\b(load|loaded|loading|done|ready|here|hey|hi|iris|you there|oriented|back)\b", re.I)
rows = []
EXTRA = f"{PROJECT_ROOT}/jobs/load-probe/data/pc_sidecars"
for p in sorted(set(glob.glob(SIDE + "/sidecars/*.turns.jsonl") + glob.glob(SIDE + "/*.turns.jsonl") + glob.glob(EXTRA + "/*.turns.jsonl")), key=os.path.basename):
    name = os.path.basename(p).replace(".turns.jsonl", "")
    if any(r["call"] == name for r in rows):
        continue
    t = [json.loads(l) for l in open(p) if l.strip()]
    for x in t:
        x["ts"] = datetime.fromisoformat(x["start"])
    t.sort(key=lambda x: x["ts"])
    you = [x for x in t if x["speaker"] == "You"]
    bot = [x for x in t if x["speaker"] == "Bot"]
    if not you or not bot:
        continue
    t0 = t[0]["ts"]
    fy = you[0]; fb = bot[0]
    end_fy = fy["ts"].timestamp() + fy["duration_s"]
    early = [f'{(x["ts"]-t0).total_seconds():6.2f}s {x["speaker"]}: {x["text"][:70]}' for x in t if (x["ts"]-t0).total_seconds() < 40]
    rows.append({"call": name, "first_seg": t0.isoformat(timespec="seconds"),
                 "first_you_text": fy["text"][:50], "first_bot_text": fb["text"][:50],
                 "gap_firstYouStart_to_firstBot_s": round(fb["ts"].timestamp() - fy["ts"].timestamp(), 2),
                 "gap_firstYouEnd_to_firstBot_s": round(fb["ts"].timestamp() - end_fy, 2),
                 "early": early})
json.dump(rows, open(sys.argv[1] if len(sys.argv) > 1 else "/dev/stdout", "w"), indent=1)
