#!/usr/bin/env python3
"""Log one relay exchange to AI_Conversation_Log.jsonl.

As of 2026-11-11, this script does not append to Call Transcript.txt,
which is retired. Official transcripts are complete spoken captures,
one file per call, in C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\logs.
Usage: log_turn.py CHANNEL USER_TEXT_FILE BOT_TEXT_FILE
"""
import sys, json, datetime, pathlib

base = pathlib.Path("/workspace/iris")
mem = base / "ai-memory"
ch, uf, bf = sys.argv[1], sys.argv[2], sys.argv[3]
u = pathlib.Path(uf).read_text(encoding="utf-8").strip()
b = pathlib.Path(bf).read_text(encoding="utf-8").strip()
ts = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %I:%M %p %Z")
iso = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
with open(mem / "AI_Conversation_Log.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"ts": iso, "role": "user", "channel": ch, "content": u}) + "\n")
    f.write(json.dumps({"ts": iso, "role": "assistant", "channel": ch, "content": b}) + "\n")
print("logged", ts, "(Call Transcript retired; spoken capture is official)")
