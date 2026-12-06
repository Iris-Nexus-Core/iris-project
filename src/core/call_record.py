#!/usr/bin/env python3
"""Call-end record keeper. Usage: call_record.py CALL_ID

As of 2026-11-11, official transcripts are complete spoken captures,
one file per call, in C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\logs,
named call-YYYY-MM-DD-NN.txt. This script does not append to
Call Transcript.txt, which is retired. The spoken capture is written
on the PC by GrokBot-CallCapture and does not depend on the app's
call file. This script still notes the call in calls_ledger.jsonl
so the daily check knows the call was handled.
"""
import sys, json, datetime, pathlib

# --- lean-out Part A, 2026-11-15, directed by Drayden ---
# CUT (stop running, never delete): this script is no longer an end-of-call step.
# The end-of-call record is now archive_call.py (stage -> CopyToBox -> sync, then
# summary), and the per-call index is ai-memory/transcripts/MANIFEST.jsonl.
# calls_ledger.jsonl is kept as history (last row 2026-11-12) and is not removed.
# The original ledger write below is intact; pass --legacy to run it on purpose.
RETIRED = True
if RETIRED and "--legacy" not in sys.argv:
    print("call_record.py is retired from the end-of-call path (lean-out Part A, 2026-11-15, directed by Drayden). "
          "Nothing written. Use archive_call.py sync + summary (see ai-memory/transcripts/README.md). "
          "To append a ledger row anyway: call_record.py --legacy CALL_ID")
    sys.exit(0)
sys.argv = [a for a in sys.argv if a != "--legacy"]
# --- end lean-out Part A, 2026-11-15, directed by Drayden ---

cid = sys.argv[1].replace("call-", "")
mem = pathlib.Path("/workspace/iris/ai-memory")
now = datetime.datetime.now().astimezone()
kind = "spoken-capture"
with open(mem / "calls_ledger.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"callId": cid, "record": kind, "at": now.isoformat()}) + "\n")
print(kind, cid)
