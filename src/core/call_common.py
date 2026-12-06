"""Shared helpers for call_handoff.py and call_gap_check.py (stdlib only, read-only on sources)."""
import datetime, glob, json, os, re
from zoneinfo import ZoneInfo
PHX = ZoneInfo("America/Phoenix")
AGENT_ID = "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"
VOICE_DIR = os.environ.get("CALL_VOICE_DIR", f"/home/box/agent-data/agents/{AGENT_ID}/voice-calls")
CAPTURE_DIR = os.environ.get("CALL_CAPTURE_DIR", "/workspace/voice-monitor/live-capture")
TIMELINE_DIR = os.environ.get("CALL_TIMELINE_DIR", "/workspace/voice-monitor/timelines")
BASE = os.environ.get("CALL_BASE", "/workspace/iris")
TRANSCRIPT = os.path.join(BASE, "Call Transcript.txt")
LEDGER = os.path.join(BASE, "ai-memory", "calls_ledger.jsonl")
HANDOFF_DIR = os.path.join(BASE, "handoff")

def norm_id(cid):
    cid = cid.strip()
    if cid.endswith(".json"): cid = cid[:-5]
    return cid[5:] if cid.startswith("call-") else cid

def fmt(ms, with_date=True):
    if not ms: return "?"
    d = datetime.datetime.fromtimestamp(ms / 1000, PHX)
    return d.strftime("%Y-%m-%d %I:%M:%S %p MST" if with_date else "%I:%M:%S %p MST")

def phx_date(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, PHX).strftime("%Y-%m-%d")

def call_path(cid):
    return os.path.join(VOICE_DIR, f"call-{norm_id(cid)}.json")

def load_call(cid):
    p = call_path(cid)
    if not os.path.exists(p): return None
    with open(p, encoding="utf-8") as f: return json.load(f)

def capture_lines(date=None):
    pat = f"day-{date}.jsonl" if date else "day-*.jsonl"
    out = []
    for p in sorted(glob.glob(os.path.join(CAPTURE_DIR, pat))):
        for line in open(p, encoding="utf-8"):
            try: o = json.loads(line)
            except Exception: continue
            o["_file"] = os.path.basename(p); out.append(o)
    return out

def recorded_ids():
    """Call ids already in Call Transcript.txt (header '| call <id> |') or calls_ledger.jsonl."""
    ids = set()
    if os.path.exists(TRANSCRIPT):
        ids |= set(re.findall(r"\| call (?:call-)?([0-9a-f-]{8,}) \|", open(TRANSCRIPT, encoding="utf-8", errors="replace").read()))
    if os.path.exists(LEDGER):
        for line in open(LEDGER, encoding="utf-8"):
            try: ids.add(norm_id(json.loads(line)["callId"]))
            except Exception: pass
    return ids
