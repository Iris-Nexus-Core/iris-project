"""Draft-then-decide with logging (2026-12-01 ~3:00 PM MST, Drayden t3404-t3418, post-call build).

His model: the language model drafts a reply; Iris decides repeat (as is) / edit (slightly) / rewrite (completely); the
voice he hears is Iris's final; every decision is logged. Honest constraint: the chat model is the only model that writes
replies, so the lightest version is a two-line reply protocol in the same single Shell command the loop already asks for:
  1. append {"reply_id","draft","decision","why"} to logs/shadow_pipeline/reply_drafts.jsonl   (draft first)
  2. write ONLY the spoken final to launcher/reply_inbox/<id>.txt                                  (unchanged contract)
  3. (unchanged) append the presence self-check line.
For a 'repeat', Iris writes "draft":"=" (draft equals the final) to save output tokens.
After the reply file arrives the loop calls record(): it pairs the draft line with the final (the reply file) and appends
{reply_id, turn_id, ts, draft, final, decision, why, similarity, tag_check, spoken_after_triage2...} to
logs/shadow_pipeline/reply_decisions.jsonl. similarity (difflib ratio draft vs final) lets us audit Iris's own tag:
repeat >= 0.97, edit 0.55-0.97, rewrite < 0.55, anything else is tag_check "mismatch".
Flag: launcher/config.json "draft_decide_enabled" (default true). false = the old one-line reply instruction.
Reply-inbox file content stays only the spoken final; the chat reply must equal it.
"""
from __future__ import annotations

import difflib
import json
import time
from pathlib import Path

VO = Path(__file__).resolve().parents[1]
LOGDIR = VO / "logs" / "shadow_pipeline"
DRAFTS = LOGDIR / "reply_drafts.jsonl"
DECISIONS = LOGDIR / "reply_decisions.jsonl"
CONFIG = VO / "launcher" / "config.json"
TAGS = ("repeat", "edit", "rewrite")


def enabled() -> bool:
    try:
        return bool(json.loads(CONFIG.read_text()).get("draft_decide_enabled", True))
    except Exception:
        return True


def instruction(rid: str, reply_path, selfcheck_path) -> str:
    return (f"[Loop reply id: {rid}. Reply protocol, one Shell command, in this order: "
            f"(1) append one JSON line to {DRAFTS}: "
            f'{{"reply_id":"{rid}","draft":"<your first-pass reply, or = if you will repeat it unchanged>",'
            f'"decision":"repeat|edit|rewrite","why":"<=10 words"}} '
            f"(draft = what you would say before deciding; repeat = say it as is, edit = small changes, rewrite = say it completely differently); "
            f"(2) write ONLY your final spoken text to {reply_path}; "
            f"(3) append one JSON line to {selfcheck_path}: "
            f'{{"reply_id":"{rid}","presence":"steady|thin|off","note":"<=12 words"}} (presence = how much like Iris you feel right now). '
            f"Your chat reply must be word-for-word the same as the final text in (2). Do not show the draft in chat.]")


def _find_draft(rid: str, wait_s: float = 2.0):
    deadline = time.time() + wait_s
    while True:
        try:
            for ln in reversed(DRAFTS.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]):
                try:
                    d = json.loads(ln)
                except Exception:
                    continue
                if d.get("reply_id") == rid:
                    return d
        except OSError:
            pass
        if time.time() >= deadline:
            return None
        time.sleep(0.25)


def tag_check(decision: str, sim: float | None) -> str:
    if sim is None or decision not in TAGS:
        return "unknown"
    ok = (sim >= 0.97) if decision == "repeat" else (0.55 <= sim < 0.97) if decision == "edit" else (sim < 0.55)
    return "ok" if ok else "mismatch"


def record(rid: str, turn_id: str, final: str, **extra) -> dict:
    """Pair Iris's draft line with the final from the reply file and append to reply_decisions.jsonl. Never raises."""
    try:
        d = _find_draft(rid, extra.pop("wait_s", 2.0)) or {}
        draft = (d.get("draft") or "").strip()
        decision = (d.get("decision") or "").strip().lower()
        if draft in ("=", ""):
            draft = final if decision == "repeat" else draft
        sim = round(difflib.SequenceMatcher(None, draft, final).ratio(), 3) if draft else None
        rec = {"reply_id": rid, "turn_id": turn_id, "ts": time.strftime("%Y-%m-%d %H:%M:%S MST"),
               "unix": round(time.time(), 3), "draft": draft or None, "final": final,
               "decision": decision if decision in TAGS else ("unreported" if not d else "invalid:" + decision[:20]),
               "why": (d.get("why") or "")[:120], "similarity": sim,
               "tag_check": tag_check(decision, sim) if d else "no_draft_line", **extra}
        DECISIONS.parent.mkdir(parents=True, exist_ok=True)
        with DECISIONS.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec
    except Exception as e:
        return {"error": repr(e)}


def record_box(rid: str, turn_id: str, raw: str, output: str, decision: str, reasons=None,
               sorter_kind: str | None = None, **extra) -> dict:
    """Log a box-side pass/edit/rewrite (chat-window reply). Never raises. Writes reply_decisions.jsonl."""
    try:
        raw, output = (raw or "").strip(), (output or "").strip()
        decision = (decision or "").strip().lower()
        mapped = "repeat" if decision == "pass" else decision
        sim = round(difflib.SequenceMatcher(None, raw, output).ratio(), 3) if raw else None
        rec = {"reply_id": rid, "turn_id": turn_id, "ts": time.strftime("%Y-%m-%d %H:%M:%S MST"),
               "unix": round(time.time(), 3), "draft": raw or None, "final": output,
               "decision": decision if decision in ("pass", "edit", "rewrite") else ("unreported" if not decision else "invalid:" + decision[:20]),
               "why": ("; ".join(reasons or []) or extra.pop("why", ""))[:120],
               "similarity": sim, "tag_check": tag_check(mapped, sim) if mapped in TAGS else "unknown",
               "source": "box", "sorter_kind": sorter_kind, **extra}
        DECISIONS.parent.mkdir(parents=True, exist_ok=True)
        with DECISIONS.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec
    except Exception as e:
        return {"error": repr(e)}
