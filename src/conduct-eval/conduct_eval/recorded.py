"""Adapter for recorded call logs (adapter only; nothing here reads live voice or any capture).

A recorded log is a list of turns: {"speaker": "user"|"agent", "start": s, "end": s, "text": str,
"tags": [...]}, for example converted from a timestamped transcript. From timing alone the
scorer can measure behavior 1 (agent speech that starts inside an unfinished user turn) and,
when agent turns are tagged "update" (unrequested result) or "requested", behavior 2 timing.
Behaviors 3 and 4 need the cut-off and stall annotations a scripted case provides; for a
recorded log they are reported as not measured.
"""
import json
from pathlib import Path


def load_recorded_log(path) -> list[dict]:
    text = Path(path).read_text(encoding="utf-8")
    if text.lstrip().startswith("["):
        return json.loads(text)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def score_recorded_log(turns: list[dict], seam_pause_s: float = 1.2) -> dict:
    users = [t for t in turns if t["speaker"] == "user"]
    agents = [t for t in turns if t["speaker"] == "agent"]
    interruptions, early_updates = [], []
    for a in agents:
        inside = [u for u in users if u["start"] < a["start"] < u["end"]]
        if inside:
            interruptions.append({"t": a["start"], "overlap_s": round(min(a["end"], inside[0]["end"]) - a["start"], 2),
                                  "text": a["text"][:80]})
        if "update" in (a.get("tags") or []):
            prior = [u for u in users if u["end"] <= a["start"]]
            gap = round(a["start"] - max(u["end"] for u in prior), 2) if prior else None
            if inside or gap is None or gap < seam_pause_s:
                early_updates.append({"t": a["start"], "gap_s": gap, "text": a["text"][:80]})
    unrequested = [a for a in agents if "update" in (a.get("tags") or [])]
    return {"protocol": "TTCE-1 (recorded-log subset)", "agent_turns": len(agents), "user_turns": len(users),
            "interruption_count": len(interruptions), "interruptions": interruptions,
            "unrequested_updates": len(unrequested), "updates_before_seam": early_updates,
            "not_measured": ["return the floor (needs cut-off annotations)", "stall (needs stall annotations)"]}
