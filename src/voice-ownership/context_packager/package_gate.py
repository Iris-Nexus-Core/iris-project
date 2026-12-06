"""Package gate, send-time (2026-12-01 ~3:00 PM MST, Drayden t3404-t3418, post-call build).

Runs in launcher/voice_loop.py right before the identity gate, on the packet that is about to be pasted into the chat.
The watcher's logged packet files are untouched (they keep the full original). Two jobs, each behind a flag in
launcher/config.json (both default ON; set false to revert, no restart needed):

1. "raw_text_out_enabled": Drayden's raw ASR words are kept out of the chat message.
   - the final '--- message ---' section (his raw words) becomes '--- his turn ---': a cortex-parsed statement
     (stutters/fillers removed, spacing and punctuation fixed, typed question/request/statement/acknowledgement,
     'likely cut off' flag, the asking sentences pulled out). Deterministic, ~1 ms, no model call.
   - his lines are removed from live_tail and recent_raw (Iris's lines stay), and in the epicenter his consecutive ASR
     fragments are merged into one cleaned entry per exchange. When single_raw_log_enabled is true, his lines are
     kept in live_tail/recent_raw so those sections are the raw back-and-forth log.
   - fast_lane (past hot-cache lines) is left as is, by design.
   The raw text goes to logs/shadow_pipeline/his_turn_parse.jsonl (reply_id, raw, cleaned, kind...) and the sent packet
   is saved to logs/shadow_pipeline/sent_packets/<reply_id>.txt.

2. "stale_sections_gate_enabled": main_thread and pinned (carried-forward, change only at call close-out) are sent on the
   first sent turn of a call, every "stale_sections_every_n_turns" (10) sent turns, when launcher/RELOAD_IDENTITY exists,
   or when their content changed; other turns get a one-line marker. The repeat block main_thread_end (a strict
   subset of main_thread) is dropped ("drop_main_thread_repeat", default true). A stale epicenter (placeholder 'STALE,
   NOT FROM THIS CALL', or a saved file older than 6 h that is not this call's) is replaced by a one-line marker.
   Decisions: logs/shadow_pipeline/package_gate.jsonl.
3. "packet_send_profile": "full" (default) keeps the packet as the two gates above leave it.
   "minimal" (2026-12-01 late, Drayden): the first sent turn of each call still gets that full packet
   (identity_core, guardrails, and the rest). Later turns in the same call are replaced by a one-line
   tag plus his new words, e.g. "[call <call_id> turn <n>]\n<words>". A new call (watcher call_started
   or call_state call_id change) resets so the next turn is full again.
   "api" (2026-12-02 1:47 AM MST, Drayden): later turns keep the full package (no thin tag); identity,
   guardrails, and carried-forward sections ride every turn; after the identity gate, render_send()
   pastes to_api_messages() as system / context / user (chat window is transport only). Cleaned
   "his turn" still follows raw_text_out_enabled.
   "api_trim" (2026-12-02 1:57 AM MST, Drayden): same API-shaped layout, but only the first sent
   turn of a call includes system setup (identity_core, guardrails, and pinned — static identity
   and values). Later turns keep the system label with an omission note, plus the running context
   summary (fast_lane, epicenter, live_tail, recent_raw, main_thread) and the new user words.
   "api_loop" (2026-12-03, Drayden t3695u): see context_packager/api_loop.py. Complete messages list every cycle
   (identity + guardrails every time, carried-state snapshot from the previous cycle, this session's earlier turns,
   his words), built and sent by api_loop via adapter.get_transport(); not selected by default. The gates in this
   file are bypassed on that path (voice_loop branches before package_gate.apply).
   Revert: set packet_send_profile to "api", "minimal", or "full" (hot-read).
   Watcher packet files, raw transcripts, epicenter writes, and the gate/parse ledgers are unchanged.
Fail safe: any error or unrecognised layout returns the payload unchanged.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

VO = Path(__file__).resolve().parent.parent
LAUNCHER = VO / "launcher"
LOGDIR = Path(os.environ.get("PACKAGE_GATE_LOGDIR", VO / "logs" / "shadow_pipeline"))
STATE = LOGDIR / "package_gate_state.json"
GATE_LOG = LOGDIR / "package_gate.jsonl"
PARSE_LOG = LOGDIR / "his_turn_parse.jsonl"
SENT_DIR = LOGDIR / "sent_packets"
WATCHER_STATE = LOGDIR / "watcher_state.json"
CONFIG = LAUNCHER / "config.json"
RELOAD_FLAG = Path(os.environ.get("IDENTITY_RELOAD_FLAG", LAUNCHER / "RELOAD_IDENTITY"))

DEFAULTS = {"raw_text_out_enabled": True, "stale_sections_gate_enabled": True, "stale_sections_every_n_turns": 10,
            "drop_main_thread_repeat": True, "his_turn_max_chars": 700, "single_raw_log_enabled": True,
            "packet_send_profile": "full"}
CALL_STATE = LAUNCHER / "call_state.json"
MINIMAL_TAG = re.compile(r"^\[call \S+ turn \d+\]\s")
GATED = ("main_thread", "pinned")
PER_TURN = "=== PER-TURN ==="
HDR = re.compile(r"(?m)^--- ([A-Za-z0-9_ ]+?) ---[ \t]*$")
EPI_UPDATED = re.compile(r"updated (\d{4}-\d\d-\d\d \d{1,2}:\d\d:\d\d [AP]M)")
STALE_AGE_S = 6 * 3600


def _cfg(name):
    try:
        v = json.loads(CONFIG.read_text()).get(name, DEFAULTS[name])
        return type(DEFAULTS[name])(v)
    except Exception:
        return DEFAULTS[name]


def _json(p: Path, default):
    try:
        return json.loads(p.read_text())
    except Exception:
        return default


# ----------------------------------------------------------------------------------------------- his-turn parsing
FILLER = re.compile(r"(?i)(?<![\w'])(?:u+h+m*|u+m+|er+m*|ah+|hm+|mm+)(?![\w'])")
DANGLING = {"the", "a", "an", "to", "of", "and", "but", "so", "if", "with", "about", "my", "your", "i",
            "is", "in", "on", "for", "or", "because", "when", "what", "then", "we", "like", "be", "as", "at", "by"}
ACK = {"okay", "ok", "yes", "yeah", "yep", "no", "nope", "sure", "alright", "right", "thanks", "thank", "good", "great",
       "fine", "cool", "got", "it", "that's", "fair", "perfect", "agreed", "exactly", "mm-hmm", "uh-huh", "you", "welcome"}
WH = r"(?:what|why|how|when|where|who|which|whose)"
AUX = r"(?:do|does|did|can|could|will|would|should|shall|is|are|was|were|have|has|am)"
_LEAD = r"(?:^|[,]\s*|\b(?:so|and|but|okay|well|then|now|also)\s+)"
Q_CUE = re.compile(rf"(?i){_LEAD}(?:{WH}\b|{AUX} (?:you|we|i|it|they|that|this|there)\b)|\?")
REQ_CUE = re.compile(r"(?i)\b(?:please|go ahead|let's|let us|make sure|don't|do not|stop|i want|i need|i'd like|i would like|"
                     r"can you|could you|would you|will you|you should|you need to|do it|fix|remove|tell me|show me)\b")


def _dedupe_runs(words: list[str]) -> list[str]:
    """Collapse stutters: repeated word runs ('I I I I') and repeated 2-3 word phrases ('so the so the')."""
    for n in (3, 2, 1):
        i, out = 0, []
        while i < len(words):
            out.append(words[i])
            i += 1
            while i + n <= len(words) and len(out) >= n and \
                    [w.lower().strip(",.") for w in words[i:i + n]] == [w.lower().strip(",.") for w in out[-n:]]:
                i += n
        words = out
    return words


def clean_asr(text: str) -> str:
    t = (text or "").replace("\u2026", " ").replace("...", " ")
    t = FILLER.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    words = _dedupe_runs(t.split(" ")) if t else []
    t = " ".join(words)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    t = re.sub(r"([,.!?])(?:\s*[,.!?])+", lambda m: m.group(0)[0], t)
    t = re.sub(r"^[,.\s]+", "", t)
    if t:
        t = t[0].upper() + t[1:]
        if t[-1] not in ".?!":
            t += "."
    return t


def _clip(t: str, n: int) -> str:
    if len(t) <= n:
        return t
    h = int(n * 0.65)
    return t[:h].rstrip() + " [... middle omitted ...] " + t[-(n - h):].lstrip()


def parse_turn(raw: str, max_chars: int = 700, merged_turns: int | None = None) -> dict:
    cleaned = clean_asr(raw)
    words = re.findall(r"[\w'-]+", cleaned.lower())
    sents = [s.strip() for s in re.split(r"(?<=[.?!])\s+", cleaned) if s.strip()]
    asks = [s for s in sents if "?" in s or Q_CUE.search(s) or REQ_CUE.search(s)]
    if len(words) <= 4 and words and all(w in ACK for w in words):
        kind = "acknowledgement"
    elif any("?" in s or Q_CUE.search(s) for s in sents):
        kind = "question"
    elif any(REQ_CUE.search(s) for s in sents):
        kind = "request"
    else:
        kind = "statement"
    last = words[-1] if words else ""
    cut = bool(words) and kind != "acknowledgement" and (len(words) <= 3 or last in DANGLING)
    return {"cleaned": cleaned, "kind": kind, "likely_cut_off": cut, "asks": [a[:200] for a in asks[:3]],
            "raw_words": len((raw or "").split()), "clean_words": len(words), "merged_turns": merged_turns,
            "text_in_packet": _clip(cleaned, max_chars)}


def render_his_turn(p: dict) -> str:
    lines = ["--- his turn ---",
             "[cortex-parsed: his raw mic transcription is kept out of this package (stutters and fillers removed, typed); "
             "it comes from live speech recognition and can still contain mis-hearings]",
             f'said: "{p["text_in_packet"]}"',
             f'type: {p["kind"]}' + ("; likely cut off or incomplete (ask him to finish rather than guess)" if p["likely_cut_off"] else "")]
    if p["asks"] and p["kind"] in ("question", "request") and len(p["asks"]) > 0 and p["asks"] != [p["cleaned"]]:
        lines.append("asks: " + " | ".join(p["asks"]))
    if p.get("merged_turns") and p["merged_turns"] > 1:
        lines.append(f'merged: {p["merged_turns"]} consecutive fragments joined into this one turn')
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------- section handling
def split_sections(payload: str):
    """(head, [(name, text)]) where head runs through the PER-TURN line. None if the layout is not recognised."""
    i = payload.find(PER_TURN)
    if i < 0:
        return None
    j = i + len(PER_TURN)
    head, body = payload[:j], payload[j:]
    ms = list(HDR.finditer(body))
    if not ms:
        return None
    pre = body[:ms[0].start()]
    secs = []
    for k, m in enumerate(ms):
        end = ms[k + 1].start() if k + 1 < len(ms) else len(body)
        secs.append((m.group(1).strip(), body[m.start():end]))
    return head + pre, secs


def _body(text: str) -> str:
    return text.split("\n", 1)[1] if "\n" in text else ""


_VOL = re.compile(r"\(\d+ day\(s\) before this turn\)|\(\d+ (?:hours?|minutes?|min|h) before this turn\)")


def _hash(text: str) -> str:
    b = _body(text)
    b = re.sub(r"(?m)^\[CARRIED FORWARD[^\n]*\n", "", b)
    return hashlib.sha1(_VOL.sub("", b).encode("utf-8", "replace")).hexdigest()[:16]


def _his_line(line: str) -> bool:
    return bool(re.match(r"^\s*\d{1,2}:\d\d:\d\d [AP]M Drayden:", line))


def drop_his_lines(text: str):
    """Remove his raw lines from live_tail / recent_raw; keep Iris's lines and the header lines."""
    lines, kept, dropped = text.split("\n"), [], 0
    for ln in lines:
        if _his_line(ln):
            dropped += 1
        else:
            kept.append(ln)
    if dropped:
        kept.insert(min(2, len(kept)), f"[{dropped} of his raw lines left out of this section; his turns are in the epicenter and 'his turn', cleaned]")
    return "\n".join(kept), dropped


_EPI_HIS = re.compile(r'^(Ep-\S+) Drayden (\d{1,2}:\d\d:\d\d [AP]M) \[asr (t\d+)\] "(.*)"\s*$')


def epicenter_clean(text: str, max_chars: int):
    """Merge each run of his consecutive ASR fragments into one cleaned entry."""
    out, run, merged_from = [], [], 0

    def flush():
        nonlocal run
        if run:
            first = run[0]
            c = clean_asr(" ".join(m.group(4) for m in run))
            out.append(f'{first.group(1)} Drayden {first.group(2)} [his turn, cleaned; {len(run)} fragment(s) merged] "{_clip(c, max_chars)}"')
            run = []
    for ln in text.split("\n"):
        m = _EPI_HIS.match(ln)
        if m:
            run.append(m)
            merged_from += 1
        else:
            flush()
            out.append(ln)
    flush()
    return "\n".join(out), merged_from


def epicenter_stale(text: str, call_started: float | None, now: float) -> str | None:
    """Reason string when the epicenter is a stale saved file (not this call's)."""
    b = _body(text)
    if b.lstrip().startswith("# EPICENTER: STALE"):
        return "placeholder_stale"
    if "current voice-loop call" in b[:300]:
        return None
    m = EPI_UPDATED.search(b[:400])
    if m:
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%d %I:%M:%S %p").timestamp()     # box clock is America/Phoenix
        except ValueError:
            return None
        if ts < now - STALE_AGE_S and (not call_started or ts < call_started - 60):
            return "saved_file_old"
    return None



def _profile() -> str:
    try:
        v = str(json.loads(CONFIG.read_text()).get("packet_send_profile") or "full").strip().lower()
    except Exception:
        v = "full"
    return v if v in ("minimal", "api", "api_trim", "api_loop", "full") else "full"


def _call_id() -> str:
    return str((_json(CALL_STATE, {}) or {}).get("call_id") or "").strip() or "unknown"


def render_minimal(user_text: str, call_id: str, n: int, reply_id: str = "") -> str:
    """One-line call tag plus his new words. reply_id is logged, not put in the tag (reader matches by timing)."""
    words = (user_text or "").strip()
    return f"[call {call_id or 'unknown'} turn {n}]\n{words}\n"


def is_minimal_packet(payload: str) -> bool:
    """True when this is a later-turn thin packet (identity_gate should be skipped)."""
    return bool(MINIMAL_TAG.match((payload or "").lstrip()))




# ----------------------------------------------------------------------------------------------- API-shaped send render
_ROLE = {"identity_core": "system", "guardrails": "system", "pinned": "system"}
_LOAD_TIME = {"identity_core", "guardrails"}
_SYSTEM_SETUP = {"identity_core", "guardrails", "pinned"}  # static identity/values; omitted after turn 1 on api_trim


def pieces_from_payload(payload: str):
    """Rebuild packager Pieces and the user message from a chat-window packet (after the gates)."""
    from context_packager import Piece, est_tokens
    sp = split_sections(payload)
    if sp is None:
        return [], (payload or "").strip()
    head, secs = sp
    pieces, user_text = [], ""
    ms = list(HDR.finditer(head))
    for k, m in enumerate(ms):
        end = ms[k + 1].start() if k + 1 < len(ms) else len(head)
        name = m.group(1).strip()
        body = _body(head[m.start():end]).strip()
        if not body:
            continue
        lt = name in _LOAD_TIME
        pieces.append(Piece(name, body, k, _ROLE.get(name, "system" if lt else "context"),
                            est_tokens(body), load_time=lt))
    for name, text in secs:
        body = _body(text).strip()
        if name in ("message", "his turn"):
            user_text = body
            continue
        if not body:
            continue
        pieces.append(Piece(name, body, len(pieces), _ROLE.get(name, "context"),
                            est_tokens(body), load_time=False))
    return pieces, user_text


def render_api_payload(payload: str, omit_system_setup: bool = False) -> str:
    """Pasteable form of to_api_messages(): labeled system / context / user. Input unchanged on failure."""
    from context_packager import to_api_messages
    pieces, user_text = pieces_from_payload(payload)
    if omit_system_setup:
        pieces = [p for p in pieces if not p.load_time and p.name not in _SYSTEM_SETUP]
    if not pieces and not user_text:
        return payload
    msgs = to_api_messages(pieces, user_text)
    parts = ["[Iris context package — API-shaped (system / context / user); chat window is transport only]"]
    if omit_system_setup:
        parts.append("======= system =======\n[system setup (identity_core, guardrails, pinned) sent on turn 1; omitted this turn]")
    seen_system = omit_system_setup
    for m in msgs:
        role = (m.get("role") or "").strip()
        content = m.get("content") or ""
        if role == "system" and not seen_system and not content.startswith("Current context"):
            label, seen_system = "system", True
        elif role == "user":
            label = "user message"
        else:
            label = "context"
        parts.append(f"======= {label} =======\n{content}")
    return "\n\n".join(parts) + "\n"


def _omit_system_setup(payload: str) -> bool:
    """True on api_trim later turns (load-time identity block already omitted or absent)."""
    if _profile() != "api_trim":
        return False
    text = payload or ""
    return "--- identity_core ---" not in text or "--- guardrails ---" not in text


def render_send(payload: str) -> str:
    """Final form pasted into the chat. No-op unless packet_send_profile is api or api_trim. Never raises."""
    try:
        if _profile() not in ("api", "api_trim"):
            return payload
        return render_api_payload(payload, omit_system_setup=_omit_system_setup(payload))
    except Exception:
        return payload

def apply(payload: str, reply_id: str = "", turn_id: str = "", user_text: str = "", merged_turns: int | None = None,
          now: float | None = None) -> str:
    """Return the payload to send. Never raises (returns the input on error)."""
    try:
        return _apply(payload, reply_id, turn_id, user_text, merged_turns, now)
    except Exception as e:                       # fail safe: full payload
        try:
            LOGDIR.mkdir(parents=True, exist_ok=True)
            with GATE_LOG.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "reply_id": reply_id,
                                     "error": repr(e)[:300], "action": "payload unchanged"}) + "\n")
        except Exception:
            pass
        return payload


def _apply(payload, reply_id, turn_id, user_text, merged_turns, now):
    now = now or time.time()
    raw_out, gate_on = _cfg("raw_text_out_enabled"), _cfg("stale_sections_gate_enabled")
    profile = _profile()
    if not (raw_out or gate_on) and profile != "minimal":
        return payload
    sp = split_sections(payload)
    if sp is None:
        if profile != "minimal":
            return payload
        # Unrecognised layout: still count the turn and thin later ones from user_text.
        call_started = _json(WATCHER_STATE, {}).get("call_started")
        call_id = _call_id()
        st = _json(STATE, {})
        first = (not st) or st.get("call_started") != call_started or st.get("call_id") != call_id
        if first:
            st = {"call_started": call_started, "call_id": call_id, "n": 0, "sections": {}}
        st["n"] = n = int(st.get("n") or 0) + 1
        st["call_id"] = call_id
        out = payload if first else render_minimal(user_text, call_id, n, reply_id)
        LOGDIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st))
        tmp.replace(STATE)
        with GATE_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(now or time.time())),
                                 "reply_id": reply_id, "turn_id": turn_id, "n": n, "first": first,
                                 "decisions": {"packet_send_profile": "minimal_first_turn_full" if first else "minimal_thin",
                                               "layout": "unrecognised"},
                                 "payload_chars_in": len(payload), "payload_chars_out": len(out),
                                 "call_started": call_started, "call_id": call_id,
                                 "packet_send_profile": "minimal_first_turn_full" if first else "minimal_thin"}) + "\n")
        if reply_id:
            SENT_DIR.mkdir(parents=True, exist_ok=True)
            (SENT_DIR / f"{reply_id}.txt").write_text(out, encoding="utf-8")
        return out
    head, secs = sp
    LOGDIR.mkdir(parents=True, exist_ok=True)
    call_started = _json(WATCHER_STATE, {}).get("call_started")
    call_id = _call_id()
    st = _json(STATE, {})
    first = (not st) or st.get("call_started") != call_started or st.get("call_id") != call_id
    if first:
        st = {"call_started": call_started, "call_id": call_id, "n": 0, "sections": {}}
    st["n"] = n = int(st.get("n") or 0) + 1
    st["call_id"] = call_id
    every = max(1, _cfg("stale_sections_every_n_turns"))
    flag = RELOAD_FLAG.exists()
    dec, new = {}, []
    in_chars = len(payload)
    for name, text in secs:
        if gate_on and name in GATED:
            h, rec = _hash(text), st["sections"].get(name) or {}
            last = rec.get("last_sent")
            if not _body(text).strip():
                reason = "empty"
            elif profile == "api":
                reason = "api_every_turn"     # API is stateless: send carried-forward sections every turn
            elif profile == "api_trim":
                # pinned is system setup (static values); main_thread is running conversation state
                if name == "pinned" and not (first or last is None):
                    reason = None
                else:
                    reason = "api_trim_every_turn"
            elif first or last is None:
                reason = "first_turn"
            elif flag:
                reason = "reload_flag"
            elif rec.get("hash") != h:
                reason = "changed"
            elif n - last >= every:
                reason = "periodic"
            else:
                reason = None
            if reason in (None,):
                dec[name] = "omitted"
                new.append(f"--- {name} ---\n[{name} unchanged since turn {last}; omitted this turn. Sent again every {every} turns or when it changes]\n")
                continue
            if reason != "empty":
                st["sections"][name] = {"hash": h, "last_sent": n}
            dec[name] = f"sent:{reason}"
        if gate_on and name == "main_thread_end" and _cfg("drop_main_thread_repeat"):
            dec[name] = "dropped_repeat"
            continue
        if gate_on and name == "epicenter":
            why = epicenter_stale(text, call_started, now)
            if why:
                dec[name] = f"stale_dropped:{why}"
                new.append("--- epicenter ---\n[no exchanges yet this call; the saved epicenter file is from an earlier call and is left out]\n")
                continue
        if raw_out and name in ("live_tail", "recent_raw"):
            if _cfg("single_raw_log_enabled"):
                dec[name] = "single_raw_log_kept"
            else:
                text, d = drop_his_lines(text)
                if d:
                    dec[name] = f"his_lines_dropped:{d}"
        if raw_out and name == "epicenter":
            text, d = epicenter_clean(text, _cfg("his_turn_max_chars"))
            if d:
                dec[name] = f"his_fragments_merged:{d}"
        if raw_out and name == "message":
            raw = _body(text).strip() or user_text
            p = parse_turn(raw, _cfg("his_turn_max_chars"), merged_turns)
            text = render_his_turn(p) + "\n"
            dec[name] = f"his_turn:{p['kind']}{'/cut_off' if p['likely_cut_off'] else ''}"
            with PARSE_LOG.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(now)), "reply_id": reply_id,
                                     "turn_id": turn_id, "raw": raw, "cleaned": p["cleaned"], "kind": p["kind"],
                                     "likely_cut_off": p["likely_cut_off"], "asks": p["asks"],
                                     "raw_words": p["raw_words"], "clean_words": p["clean_words"]}) + "\n")
        new.append(text if text.endswith("\n") else text + "\n")
    out = head + "\n" + "\n".join(t.rstrip("\n") + "\n" for t in new)
    profile = _profile()
    if profile == "minimal" and not first:
        words = (user_text or "").strip()
        if not words:
            for name, text in secs:
                if name in ("message", "his turn"):
                    words = _body(text).strip()
                    if words.startswith("said:"):
                        m = re.search(r'said:\s*"(.*)"\s*$', words, re.S)
                        words = (m.group(1) if m else words).strip()
                    break
        out = render_minimal(words, call_id, n, reply_id)
        dec["packet_send_profile"] = "minimal_thin"
    else:
        if profile == "api":
            dec["packet_send_profile"] = "api"
        elif profile == "api_trim":
            dec["packet_send_profile"] = "api_trim_first_turn_full" if first else "api_trim"
        elif profile == "minimal":
            dec["packet_send_profile"] = "minimal_first_turn_full"
        else:
            dec["packet_send_profile"] = "full"
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(STATE)
    with GATE_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(now)), "reply_id": reply_id,
                             "turn_id": turn_id, "n": n, "first": first, "every_n": every, "reload_flag_seen": flag,
                             "decisions": dec, "payload_chars_in": in_chars, "payload_chars_out": len(out),
                             "call_started": call_started, "call_id": call_id,
                             "packet_send_profile": dec.get("packet_send_profile")}) + "\n")
    if reply_id:
        SENT_DIR.mkdir(parents=True, exist_ok=True)
        (SENT_DIR / f"{reply_id}.txt").write_text(out, encoding="utf-8")
    return out
