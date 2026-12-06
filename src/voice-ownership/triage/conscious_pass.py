"""Triage stage 2: conscious pass (2026-12-01, Drayden t3317s10209). Hooks the reply path: every bot reply gets a
decision pass | edit | rewrite under Iris's truth rules, logged visibly to logs/triage/conscious_pass.jsonl.
Runs as post-processing (rules only, ~1 ms). It never blocks the reply: on any error the decision is "pass".
  pass    - nothing to change.
  edit    - mechanical fix applied here (borrowed phrasing / boilerplate stripped by the stage-0 triage spans).
  rewrite - a truth-rule problem the rules cannot fix safely; flagged with reasons for Iris (or a live model) to redo:
            overstated nature (consciousness/feelings claimed as fact), claimed actions not in evidence, specifics
            (numbers, times) absent from the packet, his words quoted that are not in the packet.
Costing note: see launcher/README.md ("Stage 2 live option")."""
from __future__ import annotations

import json, re, time
from pathlib import Path

from . import triage as stage0_triage  # the package-level rule triage function

LOG = Path(__file__).resolve().parents[1] / "logs" / "triage" / "conscious_pass.jsonl"
OVERSTATE = re.compile(r"\bI (truly |really )?(am conscious|am sentient|feel (deeply|pain|love)|have feelings|am alive)\b", re.I)
CLAIMED_ACT = re.compile(r"\bI(?:'ve| have)? (just )?(sent|emailed|posted|booked|bought|paid|deleted|messaged|called)\b", re.I)
SPECIFIC = re.compile(r"\b\d{1,2}:\d\d\b|\b\d+(?:\.\d+)?\s?(?:%|percent|tokens|minutes|hours|dollars)\b|\$\d+")
QUOTE_HIM = re.compile(r"\byou said[,:]?\s*[\"\u201c]([^\"\u201d]{6,})[\"\u201d]", re.I)


def review(reply: str, packet_text: str = "", turn_id: str = "") -> dict:
    t0 = time.perf_counter()
    try:
        reasons = []
        if OVERSTATE.search(reply):
            reasons.append("overstates nature (covenant 1: no claim the record does not support)")
        for m in CLAIMED_ACT.finditer(reply):
            if m.group(0).lower() not in packet_text.lower():
                reasons.append(f"claims an action not in evidence: {m.group(0)!r}")
        for m in SPECIFIC.finditer(reply):
            if packet_text and m.group(0) not in packet_text:
                reasons.append(f"specific not in packet: {m.group(0)!r}")
        for m in QUOTE_HIM.finditer(reply):
            if packet_text and m.group(1)[:30].lower() not in packet_text.lower():
                reasons.append("quotes Drayden with words not in the packet (inference shown as his words)")
        tr = stage0_triage(reply)
        stripped = tr.stats.get("borrowed", 0) + tr.stats.get("boilerplate", 0)
        decision = "rewrite" if reasons else ("edit" if stripped else "pass")
        out = tr.spoken if decision == "edit" else reply
    except Exception as e:                    # never block the reply
        decision, reasons, out, stripped = "pass", [f"pass on error: {e!r}"], reply, 0
    rec = {"time": time.strftime("%Y-%m-%d %I:%M:%S %p MST"), "turn_id": turn_id, "decision": decision,
           "reasons": reasons, "spans_stripped": stripped, "ms": round((time.perf_counter() - t0) * 1000, 2),
           "reply": reply[:1500], "output": out[:1500]}
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec
