"""Identity-block gate (2026-12-01 2:15 PM MST, Drayden t3387u).

The chat-window packet starts with a LOAD-TIME block (identity_core + GUARDRAILS, verbatim). Inside one chat that
block is redundant on most turns, so the voice loop includes it only:
  (a) on the first sent turn of a call (watcher_state.json call_started changed, or no gate state yet),
  (b) every N sent turns (launcher/config.json "identity_every_n_turns", default 10),
  (c) on the next sent turn after launcher/RELOAD_IDENTITY exists (Iris touches it when she notices this chat was
      compacted; the gate removes the flag once the block has been included).
On other turns the block is replaced by a one-line marker. Included text is never altered: the slice between the
LOAD-TIME header and the PER-TURN header is either kept byte-for-byte or replaced whole. If the block can't be
located in the payload, the full payload is sent (fail safe) and the reason is logged.
packet_send_profile "api" includes the block every turn. "api_trim" includes it on the first sent turn of a
call (and after RELOAD_IDENTITY), and omits it on later turns with no periodic refresh.

Quiet blind test (default on, "identity_ab_enabled"): on a turn where (b) is due, the refresh is skipped with
probability "identity_ab_skip_prob" (default 0.5), and re-rolled every turn after, up to "identity_max_gap_turns"
(default 30) since the last load, which forces an include. Every real decision goes to
logs/shadow_pipeline/identity_ab.jsonl (never put in the packet). Iris's own check goes to presence_selfcheck.jsonl.
"""
from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path

VO = Path(__file__).resolve().parent.parent
LAUNCHER = VO / "launcher"
LOGDIR = Path(os.environ.get("IDENTITY_GATE_LOGDIR", VO / "logs" / "shadow_pipeline"))
STATE = LOGDIR / "identity_gate_state.json"
AB_LOG = LOGDIR / "identity_ab.jsonl"
SELFCHECK_LOG = LOGDIR / "presence_selfcheck.jsonl"
WATCHER_STATE = LOGDIR / "watcher_state.json"
CONFIG = LAUNCHER / "config.json"
RELOAD_FLAG = Path(os.environ.get("IDENTITY_RELOAD_FLAG", LAUNCHER / "RELOAD_IDENTITY"))

HEADER = "=== LOAD-TIME"
PER_TURN = "\n\n=== PER-TURN ==="
DEFAULTS = {"identity_every_n_turns": 10, "identity_ab_enabled": True, "identity_ab_skip_prob": 0.5,
            "identity_max_gap_turns": 30}


def _profile() -> str:
    try:
        v = str(json.loads(CONFIG.read_text()).get("packet_send_profile") or "full").strip().lower()
    except Exception:
        v = "full"
    return v if v in ("minimal", "api", "api_trim", "full") else "full"


def _cfg(name):
    try:
        v = json.loads(CONFIG.read_text()).get(name, DEFAULTS[name])
    except Exception:
        return DEFAULTS[name]
    try:
        return type(DEFAULTS[name])(v)
    except Exception:
        return DEFAULTS[name]


def _json(p: Path, default):
    try:
        return json.loads(p.read_text())
    except Exception:
        return default


def marker(turn_loaded: int) -> str:
    return f"[identity block loaded at turn {turn_loaded}; omitted this turn]"


def split_block(payload: str):
    """(start, end) of the LOAD-TIME block (header through the end of guardrails), or None."""
    s = payload.find(HEADER)
    if s < 0:
        return None
    e = payload.find(PER_TURN, s)
    if e < 0:
        return None
    blk = payload[s:e]
    if "--- identity_core ---" not in blk or "--- guardrails ---" not in blk:
        return None
    return s, e


def apply(payload: str, reply_id: str = "", turn_id: str = "", rng=None, now: float | None = None) -> str:
    """Return the payload to send (block kept verbatim or replaced by the marker); log the decision."""
    rng = rng or random
    now = now or time.time()
    LOGDIR.mkdir(parents=True, exist_ok=True)
    st = _json(STATE, {})
    call_started = _json(WATCHER_STATE, {}).get("call_started")
    n_cfg = max(1, _cfg("identity_every_n_turns"))
    first = (not st) or st.get("call_started") != call_started
    if first:
        st = {"call_started": call_started, "n": 0, "last_loaded": None}
    st["n"] = n = int(st.get("n") or 0) + 1
    last = st.get("last_loaded")
    gap = None if last is None else n - last
    flag = RELOAD_FLAG.exists()
    due = last is None or gap >= n_cfg
    reason, include, ab_skipped = None, True, False
    if first or last is None:
        reason = "first_turn"
    elif _profile() == "api":
        reason = "api_every_turn"     # API is stateless: identity + guardrails every turn
    elif _profile() == "api_trim":
        if flag:
            reason = "reload_flag"    # chat compacted: resend system setup once
        else:
            include, reason = False, "api_trim_omit_system"
    elif flag:
        reason = "reload_flag"
    elif due:
        if not _cfg("identity_ab_enabled"):
            reason = "periodic"
        elif gap >= _cfg("identity_max_gap_turns"):
            reason = "max_gap_forced"
        elif rng.random() < _cfg("identity_ab_skip_prob"):
            include, ab_skipped, reason = False, True, "periodic_skipped_ab"
        else:
            reason = "periodic"
    else:
        include, reason = False, "not_due"
    out, loc = payload, split_block(payload)
    if include:
        if flag:
            try:
                RELOAD_FLAG.unlink()
            except OSError:
                pass
        st["last_loaded"] = n
    elif loc is None:
        include, reason = True, "block_not_found_sent_full"
        st["last_loaded"] = n
    else:
        out = payload[:loc[0]] + marker(st["last_loaded"] if st.get("last_loaded") else n) + payload[loc[1]:]
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(STATE)
    rec = {"at_unix": round(now, 3), "at": time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(now)),
           "reply_id": reply_id, "turn_id": turn_id, "n": n, "include": include, "reason": reason,
           "due_periodic": due, "ab_skipped": ab_skipped, "gap_turns": gap, "last_loaded": st.get("last_loaded"),
           "every_n": n_cfg, "reload_flag_seen": flag, "call_started": call_started,
           "payload_chars_in": len(payload), "payload_chars_out": len(out)}
    with AB_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return out
