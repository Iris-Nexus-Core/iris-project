"""Triage stage 1: silent sorter (2026-12-01, Drayden t3317s10209). NOT piped into the turn.
Classifies new chat-window items as answer | update | file (file/PDF) and keeps a ranked pending ledger:
pressing first, then ancillary. Rules only, no model call.
Ledger: logs/triage/pending_ledger.json (current ranked view) + logs/triage/sorted_items.jsonl (every item)."""
from __future__ import annotations

import hashlib, json, re, time
from pathlib import Path

LOGDIR = Path(__file__).resolve().parents[1] / "logs" / "triage"
LEDGER = LOGDIR / "pending_ledger.json"
ITEMS = LOGDIR / "sorted_items.jsonl"

FILE_RE = re.compile(r"\.(pdf|docx?|xlsx?|csv|pptx?|png|jpe?g|txt|md|zip)\b|\battach(ed|ment)\b|\bpdf\b|\bfile\b", re.I)
UPDATE_RE = re.compile(r"\b(done|finished|started|running|stopped|restarted|installed|fixed|failed|blocked|still|now|"
                       r"update|status|progress|ready|queued|waiting|completed|deployed)\b", re.I)
PRESSING_RE = re.compile(r"\b(blocked|blocker|failed|error|urgent|asap|need(s)? you|approve|approval|waiting on you|"
                         r"confirm|deadline|right now|can'?t|cannot|stopped|down|broke)\b|\?$", re.I)


def classify(text: str) -> dict:
    t = (text or "").strip()
    kind = "file" if FILE_RE.search(t) else ("update" if UPDATE_RE.search(t[:240]) else "answer")
    score = len(PRESSING_RE.findall(t)) * 2 + (1 if kind == "update" else 0) + (1 if t.endswith("?") else 0)
    return {"kind": kind, "rank": "pressing" if score >= 2 else "ancillary", "score": score}


def ingest(text: str, source: str = "grokbot_window", now: float | None = None) -> dict:
    now = now or time.time()
    LOGDIR.mkdir(parents=True, exist_ok=True)
    c = classify(text)
    item = {"id": hashlib.sha256((source + text).encode()).hexdigest()[:12], "t": now,
            "time": time.strftime("%Y-%m-%d %I:%M:%S %p MST", time.localtime(now)), "source": source,
            **c, "text": text[:2000]}
    led = json.loads(LEDGER.read_text()) if LEDGER.exists() else {"pending": []}
    if item["id"] not in {p["id"] for p in led["pending"]}:
        led["pending"].append(item)
        with ITEMS.open("a") as fh:
            fh.write(json.dumps(item) + "\n")
    led["pending"].sort(key=lambda p: (p["rank"] != "pressing", -p["score"], -p["t"]))
    led["updated"] = item["time"]
    LEDGER.write_text(json.dumps(led, indent=1))
    return item


def resolve(item_id: str) -> bool:
    led = json.loads(LEDGER.read_text()) if LEDGER.exists() else {"pending": []}
    n = len(led["pending"])
    led["pending"] = [p for p in led["pending"] if p["id"] != item_id]
    LEDGER.write_text(json.dumps(led, indent=1))
    return len(led["pending"]) < n
