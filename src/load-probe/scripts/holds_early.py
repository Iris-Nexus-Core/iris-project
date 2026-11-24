#!/usr/bin/env python3
"""Early-call 'remote_silence' holds (Bot silent while awaiting bot) from silence-gate sidecars. Read-only."""
import json, glob, os, sys
from datetime import datetime
out = []
for p in sorted(glob.glob("/workspace/iris/jobs/load-probe/data/pc_sidecars/*.holds.jsonl")):
    ev = [json.loads(l) for l in open(p) if l.strip()]
    gs = next((e for e in ev if e["event"] == "gate_start"), None)
    turns_p = p.replace(".holds.", ".turns.")
    first_seg = None
    if os.path.exists(turns_p):
        ts = [datetime.fromisoformat(json.loads(l)["start"]) for l in open(turns_p) if l.strip()]
        first_seg = min(ts)
    gs_t = datetime.fromisoformat(gs["t"]) if gs else None
    holds = [e for e in ev if e["event"] == "hold_end" and e.get("start_offset_s", 1e9) < 120]
    out.append({"call": os.path.basename(p).split(".")[0],
                "gate_start": gs["t"] if gs else None,
                "gate_to_first_speech_s": round((first_seg - gs_t).total_seconds(), 2) if gs_t and first_seg else None,
                "early_holds": [{"start_offset_s": h["start_offset_s"], "held_s": h["held_s"], "track": h["track"]} for h in holds]})
json.dump(out, open(sys.argv[1], "w"), indent=1) if len(sys.argv) > 1 else None
for o in out:
    print(o["call"], o["gate_start"], "gate->1st speech", o["gate_to_first_speech_s"], o["early_holds"])
