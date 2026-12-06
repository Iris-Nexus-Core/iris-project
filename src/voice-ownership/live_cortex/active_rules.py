"""Active assembler rules (context cortex evaluate-and-adjust loop; Drayden, live call 77659293, request
2026-11-28 10:54 PM MST). Stdlib only, no model, no network; safe on the in-call path.

ONE versioned file holds the rule values adopted from Qwen's between-call proposals:
    live_cortex/adjustments/active_rules.json   {"v":1, "version":N, "updated", "applied_ids", "rules": {key: value}}
    live_cortex/adjustments/versions/active_rules.vNNNN.json   every version ever written (rollback source)
Readers (levers.active_levers, fast_lane, hot_cache, core/importance.py) call get()/overrides(). A key that is
absent means "use the code default". Every value is re-checked against ALLOWLIST bounds at READ time too, so a
hand-edited or corrupt file can never push a knob out of bounds (bad value -> default). Any error -> defaults.

Adoption timing: the applier (evaladj.py) only writes this file when no call is live (status.json call_live false
and audio not RED), so a live call always sees one stable version; the next call reads the new one at open.
Identity, guardrail, consent and core files are never in ALLOWLIST and never readable through this module.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PATH = HERE / "adjustments" / "active_rules.json"
LOCKED_WORDS = ("guest", "personb", "consent", "guardrail", "identity", "voiceprint", "personf", "ethics", "holism")
PHRASE_RX = re.compile(r"^[a-z][a-z' ]{2,39}$")

# key -> spec. kind: int (bounded), phrase_add (append one literal phrase to a list), review (never auto-applied).
# file/location are the rule's home in code; current() reads the code default the override replaces.
ALLOWLIST: dict[str, dict] = {
    # per-turn packet (v2 profile) section caps, estimated tokens; total_cap_tokens 8000 stays code-enforced
    "levers_v2.pinned_notes.cap_tokens": {"kind": "int", "min": 300, "max": 1500,
        "file": "config/voice_ownership.json", "location": "packet_levers_v2.pinned_notes.cap_tokens"},
    "levers_v2.active_turn_extras.main_thread.cap_tokens": {"kind": "int", "min": 400, "max": 1500,
        "file": "config/voice_ownership.json", "location": "packet_levers_v2.active_turn_extras.main_thread.cap_tokens"},
    "levers_v2.active_turn_extras.epicenter.cap_tokens": {"kind": "int", "min": 600, "max": 2000,
        "file": "config/voice_ownership.json", "location": "packet_levers_v2.active_turn_extras.epicenter.cap_tokens"},
    "levers_v2.active_turn_extras.recent_raw.cap_tokens": {"kind": "int", "min": 1000, "max": 4000,
        "file": "config/voice_ownership.json", "location": "packet_levers_v2.active_turn_extras.recent_raw.cap_tokens"},
    # fast lane (no-model exact search) caps and noise floor
    "fast_lane.MAX_KEYWORDS": {"kind": "int", "min": 3, "max": 8,
        "file": "jobs/voice-ownership/shadow_pipeline/fast_lane.py", "location": "MAX_KEYWORDS"},
    "fast_lane.MAX_HITS": {"kind": "int", "min": 2, "max": 8,
        "file": "jobs/voice-ownership/shadow_pipeline/fast_lane.py", "location": "MAX_HITS"},
    "fast_lane.SINGLE_KEYWORD_MIN_LEN": {"kind": "int", "min": 5, "max": 10,
        "file": "jobs/voice-ownership/shadow_pipeline/fast_lane.py", "location": "SINGLE_KEYWORD_MIN_LEN"},
    "fast_lane.SECTION_CAP_TOKENS": {"kind": "int", "min": 400, "max": 800,
        "file": "jobs/voice-ownership/shadow_pipeline/fast_lane.py", "location": "SECTION_CAP_TOKENS"},
    "fast_lane.HIT_CHARS": {"kind": "int", "min": 160, "max": 480,
        "file": "jobs/voice-ownership/shadow_pipeline/fast_lane.py", "location": "HIT_CHARS"},
    # hot cache per-pull budget (Drayden: ~400-800 tokens per pull)
    "hot_cache.RETURN_BUDGET_BYTES": {"kind": "int", "min": 1600, "max": 3200,
        "file": "hot_cache/hot_cache.py", "location": "RETURN_BUDGET_BYTES"},
    # importance ranking weights (fixed rules at capture; level high >= 3, medium 2)
    **{f"importance.WEIGHT.{k}": {"kind": "int", "min": 1, "max": 3,
        "file": "core/importance.py", "location": f"WEIGHT['{k}']"}
       for k in ("decision", "correction", "personal", "open_ask", "repeat")},
    # importance rule patterns: add one literal phrase (escaped, word-bounded) to a kind; never remove built-ins
    **{f"importance.extra_phrases.{k}": {"kind": "phrase_add", "max_items": 20,
        "file": "core/importance.py", "location": f"_R['{k}'] (+ extra literal phrases)"}
       for k in ("decision", "correction", "personal", "open_ask")},
    # Drayden set these explicitly tonight: shown to the model, never auto-applied (always needs_review)
    "levers_v2.total_cap_tokens": {"kind": "review", "file": "config/voice_ownership.json",
        "location": "packet_levers_v2.total_cap_tokens", "why": "Drayden set 8,000"},
    "hot_cache.RECENT_DAYS": {"kind": "review", "file": "hot_cache/two_pass.json + hot_cache.py",
        "location": "recent_days / RECENT_DAYS_DEFAULT", "why": "Drayden set the 7-day first search"},
    "session_timeline.TOTAL_BYTES": {"kind": "review", "file": "core/session_timeline.py",
        "location": "TOTAL_BYTES", "why": "Drayden set 60 KB"},
    "epicenter.MAX_ENTRIES": {"kind": "review", "file": "core/epicenter.py",
        "location": "MAX_ENTRIES", "why": "Drayden set 10 exchanges"},
    "levers_v2.section_order": {"kind": "review", "file": "jobs/voice-ownership/context_packager/levers.py",
        "location": "PER_TURN_V2 / ORDER_V2 / TRIM_V2", "why": "code constant; order change needs review"},
}
MAX_REL_STEP = 0.5   # an int knob may move at most 50% of its current value per proposal


def path() -> Path:
    return Path(os.environ.get("ACTIVE_RULES_PATH") or DEFAULT_PATH)


_CACHE = {"key": None, "doc": None}


def load() -> dict:
    """Whole active-rules document ({} rules on any error). mtime-cached."""
    p = path()
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return {"v": 1, "version": 0, "rules": {}}
    if _CACHE["key"] == key and _CACHE["doc"] is not None:
        return _CACHE["doc"]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("rules"), dict):
            raise ValueError("bad doc")
    except Exception:
        doc = {"v": 1, "version": 0, "rules": {}, "_error": "unreadable"}
    _CACHE.update(key=key, doc=doc)
    return doc


def phrase_ok(s) -> bool:
    if not isinstance(s, str):
        return False
    s2 = s.strip().lower()
    return bool(PHRASE_RX.match(s2)) and not any(w in s2 for w in LOCKED_WORDS)


def value_ok(key: str, value) -> bool:
    spec = ALLOWLIST.get(key)
    if not spec:
        return False
    if spec["kind"] == "int":
        return isinstance(value, int) and not isinstance(value, bool) and spec["min"] <= value <= spec["max"]
    if spec["kind"] == "phrase_add":
        return (isinstance(value, list) and len(value) <= spec["max_items"] and all(phrase_ok(x) for x in value))
    return False   # review-only keys are never readable as overrides


def get(key: str, default):
    try:
        v = load()["rules"].get(key, None)
        return v if v is not None and value_ok(key, v) else default
    except Exception:
        return default


def overrides(prefix: str) -> dict:
    """{suffix: value} for every valid key starting with prefix (e.g. 'levers_v2.')."""
    out = {}
    try:
        for k, v in (load().get("rules") or {}).items():
            if k.startswith(prefix) and value_ok(k, v):
                out[k[len(prefix):]] = v
    except Exception:
        return {}
    return out
