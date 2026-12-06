"""awareness_core_app_voice: boundary-only Awareness Core hook for Grok Bot *app* voice calls (2026-12-03).

This is NOT the Iris launcher voice_loop / api_loop path. That path already has require_packet
inside api_loop.cycle and is a different call id (cYYYYMMDD-HHMMSS-xxxx in launcher/call_state.json).

A Grok Bot app voice call wakes THIS Iris as [inbound] messages from voice:call-<uuid>. There is no
Grok Bot app code on the box to hook, and this module does not run by itself inside the app. The only
attachment is this Iris agent's own turn:

  open  = first inbound on voice:call-<id>  -> receive() once, record the open sha, do not write the packet
  close = final call-ended inbound (address then closes) -> commit() once, only if the open sha still
          matches AND the caller supplies his_words and reply (no silent default)

Mid-call app turns stay ungated. A receive that is not then used in the model's context is not continuity;
this helper returns the packet, and the agent has to actually use it.

Same packet, same file (api_loop_state/awareness_chain.json via API_LOOP_DIR). Not a second chain.
commit() (unchanged) writes cycle+1 with session CHAT_SESSION ("chat"), not the app call id. his_last
is stored verbatim with no character cap (2026-12-05 uncap, call f9cb641a); my_last is still clipped
to 240. That is a real write to the chain. Do not call close on a call
that was not opened, and do not invent his_words/reply.

Hard safety: call ce428c54-b40f-448d-8bf9-f177378b26a3 (the 2026-12-03 app call that was already open
when this hook was built) is blocked. It was not received at start; a close commit on it must never run.

lock() in awareness_core_chat is intentionally not changed. It still only looks at voice_loop.py `run`
pids and call_state phase/want. It does NOT see this hold file. While an app call is marked holding:
  - this module refuses a second open and refuses close if the sha moved
  - a mid-call chat awareness_core_chat.commit() can still write the packet (the known integrity hole)
app_call_holds_chain() is exported for a later isolated lock() change if he asks; it is not wired in.

Does not start voice_loop, does not touch the 60 Hz window, does not enable xai_api, does not paste,
does not change call_state. Other bots and sand-sub executors are refused by the existing authorized()
check; this module does not whitelist them, and it does not call receive/commit when unauthorized
(so a refused caller does not even append a refuse line).

CLI (set API_LOOP_DIR for isolated runs; never point a test at the live api_loop_state dir):
  python3 awareness_core_app_voice.py open  --call-id UUID
  python3 awareness_core_app_voice.py close --call-id UUID --his "words" --reply "text"
  python3 awareness_core_app_voice.py status [--call-id UUID]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

VO = Path(__file__).resolve().parent.parent
if str(VO) not in sys.path:
    sys.path.insert(0, str(VO))
from context_packager import api_loop as AL  # noqa: E402
from context_packager import awareness_core_chat as ACC  # noqa: E402

HOLD_NAME = "app_voice_hold.json"
# This open call was already in progress when the hook was built. Never arm or close-commit it.
BLOCKED_CALL_IDS = frozenset({"ce428c54-b40f-448d-8bf9-f177378b26a3"})


def normalize_call_id(raw: str | None) -> str:
    s = (raw or "").strip()
    if s.lower().startswith("voice:"):
        s = s[6:]
    if s.lower().startswith("call-"):
        s = s[5:]
    return s.strip().lower()


def is_blocked(call_id: str | None) -> bool:
    return normalize_call_id(call_id) in BLOCKED_CALL_IDS


def hold_path() -> Path:
    return AL.DIR / HOLD_NAME


def read_hold() -> dict | None:
    p = hold_path()
    if not p.is_file():
        return None
    try:
        h = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    return h if isinstance(h, dict) else None


def app_call_holds_chain() -> dict:
    """For a later isolated lock() change if asked. Not consulted by awareness_core_chat.lock() today."""
    h = read_hold()
    if h and h.get("status") == "holding" and h.get("call_id") and h.get("open_sha"):
        return {"holding": True, "call_id": h.get("call_id"), "open_sha": h.get("open_sha"),
                "why": f"app voice call {h.get('call_id')} is marked holding"}
    return {"holding": False, "call_id": None, "open_sha": None, "why": "no app voice call marked holding"}


def _write_hold(obj: dict) -> None:
    AL.DIR.mkdir(parents=True, exist_ok=True)
    hold_path().write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _clear_hold() -> None:
    p = hold_path()
    if p.is_file():
        p.unlink()


def _refuse(reason: str, **kw) -> dict:
    out = {"ok": False, "armed": False, "written": False, "reason": reason}
    out.update(kw)
    return out


def _require_iris() -> dict | None:
    ok, cid, _why = ACC.authorized()
    if ok:
        return None
    return _refuse("not this Iris; packet was not read or written", authorized=False, caller=cid)


def open_call(call_id: str) -> dict:
    """Receive once at the first inbound of an app voice call. Does not write the packet. Arms a hold."""
    gate = _require_iris()
    if gate:
        return gate
    cid = normalize_call_id(call_id)
    if not cid:
        return _refuse("no call id")
    if is_blocked(cid):
        return _refuse(
            "blocked call id: this call was already open when the hook was built and was not received at start; "
            "will not arm and will not commit",
            blocked=True, call_id=cid)
    h = read_hold()
    if h and h.get("status") == "holding" and h.get("call_id"):
        if h.get("call_id") == cid:
            return _refuse("already holding this call; will not receive again", call_id=cid, hold=h)
        return _refuse(f"another app call already holds the marked chain: {h.get('call_id')}",
                       call_id=cid, hold=h)
    r = ACC.receive()
    if r.get("authorized") is False:
        return _refuse(r.get("reason") or "not this Iris; packet was not read",
                       authorized=False, caller=r.get("caller"), receive=r)
    if not r.get("packet") or not r.get("sha"):
        return _refuse("receive did not return the current packet; not armed",
                       call_id=cid, receive=r, sha=r.get("sha"))
    hold = {"schema": 1, "status": "holding", "call_id": cid, "open_sha": r["sha"],
            "open_cycle": r.get("cycle"), "open_session": r.get("session"),
            "opened_at": AL._now()}
    _write_hold(hold)
    return {"ok": True, "armed": True, "written": False, "call_id": cid, "sha": r["sha"],
            "cycle": r.get("cycle"), "session": r.get("session"), "written_at": r.get("written_at"),
            "locked": r.get("locked"), "lock_why": r.get("lock_why"), "rendered": r.get("rendered"),
            "hold": hold, "reason": "received and armed; packet not written; mid-call turns stay ungated"}


def close_call(call_id: str, his_words: str | None = None, reply: str | None = None) -> dict:
    """Commit once at the call-ended inbound, only if the open sha still matches and both texts are supplied."""
    gate = _require_iris()
    if gate:
        return gate
    cid = normalize_call_id(call_id)
    if not cid:
        return _refuse("no call id")
    if is_blocked(cid):
        return _refuse(
            "blocked call id: this call was already open when the hook was built and was not received at start; "
            "will not commit",
            blocked=True, call_id=cid)
    h = read_hold()
    if not h or h.get("status") != "holding" or h.get("call_id") != cid or not h.get("open_sha"):
        return _refuse("no open receive for this call; will not commit", call_id=cid, hold=h)
    if not (his_words or "").strip() or not (reply or "").strip():
        return _refuse(
            "close commit requires his_words and reply; no silent default; packet not written",
            call_id=cid, open_sha=h.get("open_sha"))
    st = ACC.status()  # no receive log line; verifies the file now
    if st.get("authorized") is False:
        return _refuse(st.get("reason") or "not this Iris; packet was not read",
                       authorized=False, caller=st.get("caller"))
    cur_sha = st.get("sha")
    if cur_sha != h["open_sha"]:
        return _refuse(
            "chain moved since open receive (sha mismatch); not overwriting",
            call_id=cid, open_sha=h["open_sha"], current_sha=cur_sha, hold_still=True)
    res = ACC.commit(h["open_sha"], his_words, reply)
    if res.get("ok") and res.get("written"):
        _clear_hold()
        return {"ok": True, "armed": False, "written": True, "call_id": cid,
                "cycle": res.get("cycle"), "sha": res.get("sha"), "prev_sha": res.get("prev_sha"),
                "session": ACC.CHAT_SESSION,
                "reason": "committed at close; session is chat (existing commit), not the app call id",
                "commit": res}
    return _refuse("commit refused; packet not written; hold left in place",
                   call_id=cid, open_sha=h["open_sha"], commit=res, hold_still=True)


def hook_status(call_id: str | None = None) -> dict:
    gate = _require_iris()
    if gate:
        return gate
    h = read_hold()
    cid = normalize_call_id(call_id) if call_id else (h or {}).get("call_id")
    st = ACC.status()
    return {"ok": True, "call_id": cid, "blocked": bool(cid and is_blocked(cid)),
            "hold": h, "holding": bool(h and h.get("status") == "holding"),
            "packet_sha": st.get("sha"), "cycle": st.get("cycle"), "session": st.get("session"),
            "written_at": st.get("written_at"), "locked": st.get("locked"), "lock_why": st.get("lock_why"),
            "app_holds": app_call_holds_chain(),
            "note": "lock() does not consult this hold; a chat commit can still write while holding"}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("open")
    o.add_argument("--call-id", required=True)
    c = sub.add_parser("close")
    c.add_argument("--call-id", required=True)
    c.add_argument("--his", default=None)
    c.add_argument("--reply", default=None)
    s = sub.add_parser("status")
    s.add_argument("--call-id", default=None)
    a = ap.parse_args()
    if a.cmd == "open":
        out = open_call(a.call_id)
    elif a.cmd == "close":
        out = close_call(a.call_id, a.his, a.reply)
    else:
        out = hook_status(a.call_id)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    sys.exit(0 if out.get("ok") else 1)
