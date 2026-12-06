"""F32 thread return ("where we left off") and F34 never guess a thread, Iris side.

Design follows base_agent_beta.threads (switch stack, one-line "where we left off", refuse on no
match, ask on several), reduced to what a recorded Iris call can support; written fresh here,
no base code edited. Iris rule from call 592b9474 (TT-L06, Wins and Misses 11:21:54-11:22:06):
"back on track" / "continue where you left off" means the last conversational thread, not the
last thing said, and never a landed result.
"""
import re

from ._base import content_words, overlap
from .hold import has_marker

RETURN_MARKERS = ["back on track", "where you left off", "broke context", "where were we",
                  "killing a really great conversation"]
FINISHED = re.compile(r"\bthat'?s (?:the )?whole of it\b", re.I)
MIN_WORDS = 6        # an agent turn with fewer content words is a meta line, not a thread
META = re.compile(r"^\s*(?:yes|yeah|okay|ok|sure|on it|back on track|right)[.!]?\s*$", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+")


def last_point(text: str) -> str:
    """The last complete sentence of a turn (the point to resume from)."""
    parts = [p for p in _SENT.split((text or "").strip()) if p.strip()]
    full = [p for p in parts if p.rstrip()[-1:] in ".!?"]
    return (full or parts or [""])[-1].strip()


class ThreadStack:
    """Conversational threads for one call. Updates never become threads."""

    def __init__(self, cap: int = 10):
        self.cap = cap
        self.frames: list[dict] = []
        self.events: list[dict] = []

    def agent_said(self, text: str, label: str | None = None, is_update: bool = False) -> None:
        if is_update or META.match(text or "") or FINISHED.search(text or "") or len(content_words(text)) < MIN_WORDS:
            self.events.append({"event": "ignored", "why": "update or meta line", "text": text[:60]})
            return
        label = label or " ".join(content_words(text)[:4]) or "thread"
        cont = (text or "").lstrip()[:1].islower()          # starts mid-sentence: a continuation
        if self.frames and (cont or self.frames[-1]["label"] == label or overlap(text, self.frames[-1]["text"]) > 0.2
                            or overlap(self.frames[-1]["text"], text) > 0.2):
            self.frames[-1]["text"] += " " + text
            self.frames[-1]["last_point"] = last_point(self.frames[-1]["text"])
        else:
            self.frames.append({"label": label, "text": text, "last_point": last_point(text)})
            self.frames = self.frames[-self.cap:]

    def left_off(self) -> dict:
        if not self.frames:
            return {"ok": False, "reason": "no conversational thread yet; ask, do not guess"}
        f = self.frames[-1]
        return {"ok": True, "label": f["label"], "where_we_left_off": f["last_point"]}

    def match(self, query: str) -> dict:
        """F34: one match opens it, several get a question back, none is refused."""
        q = set(content_words(query))
        hits = [f for f in self.frames if q & set(content_words(f["label"] + " " + f["text"]))]
        if not hits:
            return {"ok": False, "kind": "refused", "reason": "no thread matches; not opening a guess"}
        if len(hits) > 1:
            return {"ok": False, "kind": "ask", "question": "Which one: " + "; ".join(h["label"] for h in hits) + "?"}
        return {"ok": True, "kind": "open", "label": hits[0]["label"], "where_we_left_off": hits[0]["last_point"]}


def check_return(stack: ThreadStack, reply: str) -> dict:
    """Does a reply to "back on track" resume the thread? Refuses result text and false endings."""
    lo = stack.left_off()
    if not lo["ok"]:
        return {"ok": False, "reason": lo["reason"]}
    if FINISHED.search(reply or ""):
        return {"ok": False, "reason": "declares the thread finished instead of resuming it", "expected": lo}
    m = overlap(lo["where_we_left_off"], reply) if lo["where_we_left_off"] else 0
    same = overlap(reply, stack.frames[-1]["text"])
    ok = m >= 0.4 or same >= 0.2
    why = ("resumes from the left-off point" if m >= 0.4 else "stays on the same thread" if ok
           else "does not pick up the left-off point")
    return {"ok": ok, "match": m, "same_thread": same, "expected": lo, "reason": why}


def audit_recorded(turns: list[dict]) -> dict:
    """Read-only. At each "back on track"-style request, rebuild the thread stack from the agent turns
    that had started before the request ended, then compare the next agent reply with the left-off point."""
    rows, seen = [], set()
    ordered = sorted(turns, key=lambda t: t["start"])
    for i, t in enumerate(ordered):
        if t["speaker"] != "user" or not has_marker(t["text"], RETURN_MARKERS):
            continue
        nxt = next((a for a in ordered[i + 1:] if a["speaker"] == "agent" and a["start"] >= t["end"] - 0.5
                    and "update" not in (a.get("tags") or []) and not META.match(a["text"])), None)
        if nxt is None or nxt["start"] in seen:
            continue
        seen.add(nxt["start"])
        st = ThreadStack()
        for a in ordered:
            if a["speaker"] == "agent" and a["start"] < t["end"]:
                st.agent_said(a["text"], is_update="update" in (a.get("tags") or []))
        r = check_return(st, nxt["text"])
        verdict = "resumed" if r["ok"] else ("partial" if (r.get("match") or 0) >= 0.2 else "missed")
        rows.append({"request_clock": t.get("clock"), "request": t["text"][-70:], "reply_clock": nxt.get("clock"),
                     "reply": nxt["text"][:90], "verdict": verdict, "match": r.get("match"),
                     "same_thread": r.get("same_thread"), "reason": r["reason"],
                     "left_off": (r.get("expected") or {}).get("where_we_left_off")})
    return {"adapter": "iris_integration.threads.audit_recorded (read-only)", "requests": len(rows),
            "resumed": sum(r["verdict"] == "resumed" for r in rows),
            "partial": sum(r["verdict"] == "partial" for r in rows),
            "missed": sum(r["verdict"] == "missed" for r in rows), "rows": rows,
            "limits": "Agent-thread returns only. A request to return to the user's own open question "
                      "(e.g. 11:04:26) is go-back-one-turn, covered by iris_integration.replay. Thread "
                      "boundaries come from word overlap and mid-sentence starts, so they are approximate."}
