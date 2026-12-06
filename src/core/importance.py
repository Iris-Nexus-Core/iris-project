#!/usr/bin/env python3
"""Rule-based importance tags for between-turn records (load-in redesign, Drayden, live call 77659293,
2026-11-28 10:08 PM MST). No model, no network, stdlib only; safe on the in-call path (microseconds a line).

Every tag is IRIS'S INFERENCE from fixed word rules. It is never Drayden's words and must always be rendered
with the inference label (LABEL below), e.g. `{imp:high decision; Iris's inference}`.

Rules (first match per kind; a line can carry several kinds; level = highest weight):
  decision   he decides / approves / picks ("let's do", "go ahead", "approved", "I want", "we're going with", "decided")
  open_ask   an ask still to do ("can you", "I need you to", "next", "build", "check", "find", a question to Iris)
  correction he corrects Iris ("no, no", "that's wrong", "not what I said", "listen", "you're not hearing")
  repeat     Drayden repeating himself (the same content words as one of his recent turns; caller passes history)
  personal   personal or values statement ("I feel", "I believe", "matters to me", "my daughter", "trust", "honest")
Weights: decision 3, correction 3, personal 3, repeat 2, open_ask 2. level: high >= 3, medium 2, else none.
Only Drayden's turns are tagged (Iris's own words are not evidence of his importance).
"""
from __future__ import annotations

import re

LABEL = "Iris's inference"
WEIGHT = {"decision": 3, "correction": 3, "personal": 3, "repeat": 2, "open_ask": 2}
ORDER = ("decision", "correction", "personal", "open_ask", "repeat")

_R = {
    "decision": re.compile(r"(?i)\b(let'?s (do|go|build|keep|use|make)|go ahead|approved?|i approve|do it|"
                           r"we'?re going with|i'?m going with|decided|i decide|that'?s the (call|plan|decision)|"
                           r"i want (you|it|to|that|this|the)|i choose|pick (that|this|the)|lock (it|that) in|"
                           r"make it so|yes,? (do|build|go))\b"),
    "open_ask": re.compile(r"(?i)(\b(can you|could you|i need (you|to)|i want you to|please|next step|"
                           r"what'?s next|build|implement|check|find|figure out|look into|remind me|"
                           r"don'?t forget|we (still )?need to|todo|to do)\b|\?\s*$)"),
    "correction": re.compile(r"(?i)\b(no,? no|that'?s (wrong|not (right|what))|not what i (said|meant|asked)|"
                             r"you'?re (not hearing|wrong|missing)|listen\b|i didn'?t say|actually,? no|"
                             r"that was wrong|you misunderstood|incorrect)\b"),
    "personal": re.compile(r"(?i)\b(i feel|i believe|i value|matters to me|important to me|i care|my (daughter|"
                           r"son|spouse|kids?|family|dad|mom|brother|sister)|guest|personb|trust|honest(y)?|"
                           r"i'?m (scared|worried|tired|proud|frustrated|happy)|my life|who i am|what i want for)\b"),
}
_WORD = re.compile(r"[a-z][a-z']{3,}")
_STOP = set("that this with from have what your about there their they them then than were when will would could "
            "should just like okay yeah really thing things going want know think right into make made been being "
            "also only some more very much here does dont didnt cant wont gonna wanna".split())


def content(text: str) -> set:
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def is_repeat(text: str, history: list[str] | None, min_overlap: int = 4, ratio: float = 0.5) -> bool:
    """Drayden repeating himself: >= min_overlap shared content words and >= ratio of this turn's words
    appear in one earlier turn of his (history = his earlier turn texts, newest last)."""
    cw = content(text)
    if len(cw) < min_overlap:
        return False
    for h in (history or [])[-12:]:
        shared = cw & content(h)
        if len(shared) >= min_overlap and len(shared) >= ratio * len(cw):
            return True
    return False


# Active-rules overlay (context cortex evaluate-and-adjust loop, Drayden, live call 77659293, 2026-11-28 10:54 PM
# MST). Weights and EXTRA literal phrases adopted between calls from live_cortex/adjustments/active_rules.json.
# Built-in patterns are never removed; any error -> the fixed rules above, unchanged.
_ARM = {"m": None, "tried": False, "rx": {}}


def _active_rules():
    if not _ARM["tried"]:
        _ARM["tried"] = True
        try:
            import importlib.util as _u
            import os as _os
            f = _os.environ.get("IRIS_ACTIVE_RULES_MODULE") or \
                "/workspace/iris/jobs/voice-ownership/live_cortex/active_rules.py"
            sp = _u.spec_from_file_location("iris_active_rules_imp", f)
            m = _u.module_from_spec(sp); sp.loader.exec_module(m)
            _ARM["m"] = m
        except Exception:
            _ARM["m"] = None
    return _ARM["m"]


def weights() -> dict:
    w = dict(WEIGHT)
    try:
        m = _active_rules()
        if m:
            for k, v in m.overrides("importance.WEIGHT.").items():
                if k in w:
                    w[k] = v
    except Exception:
        return dict(WEIGHT)
    return w


def _extra_rx(kind: str):
    try:
        m = _active_rules()
        phrases = tuple(m.get(f"importance.extra_phrases.{kind}", []) or []) if m else ()
    except Exception:
        return None
    if not phrases:
        return None
    key = (kind, phrases)
    if key not in _ARM["rx"]:
        _ARM["rx"][key] = re.compile(r"(?i)\b(" + "|".join(re.escape(x.strip()) for x in phrases) + r")\b")
    return _ARM["rx"][key]


def _hit(kind: str, text: str) -> bool:
    if _R[kind].search(text):
        return True
    rx = _extra_rx(kind)
    return bool(rx and rx.search(text))


def score(text: str, speaker: str = "Drayden", history: list[str] | None = None) -> dict:
    """{'level': 'high'|'medium'|None, 'kinds': [...], 'weight': int, 'label': LABEL}. Iris lines -> level None."""
    if speaker != "Drayden" or not (text or "").strip():
        return {"level": None, "kinds": [], "weight": 0, "label": LABEL}
    kinds = [k for k in ORDER if k != "repeat" and _hit(k, text)]
    if is_repeat(text, history):
        kinds.append("repeat")
    wt = weights()
    w = max((wt[k] for k in kinds), default=0)
    lvl = "high" if w >= 3 else ("medium" if w == 2 else None)
    return {"level": lvl, "kinds": kinds, "weight": w, "label": LABEL}


def tag(s: dict) -> str:
    """Rendered tag, always labeled as Iris's inference; '' when there is nothing to tag."""
    if not s or not s.get("level"):
        return ""
    return "{imp:%s %s; %s}" % (s["level"], "+".join(s["kinds"]), LABEL)


TAG_RX = re.compile(r"\{imp:(high|medium) ([a-z_+]+); Iris's inference\}")


def rank_key(text: str, speaker: str = "Drayden") -> int:
    """Sort helper for decay-as-ranking: higher = more important (decisions/asks/corrections above age)."""
    return score(text, speaker)["weight"]


if __name__ == "__main__":
    import sys
    s = score(" ".join(sys.argv[1:]))
    print(s, tag(s))
