"""api_loop: API-shaped turn loop (built 2026-12-03 ~2:45 PM MST, Drayden t3695u / t3696u).

Packet profile `api_loop` (launcher/config.json -> packet_send_profile; hot-read; NOT selected by default).
Every cycle builds a COMPLETE API messages list and hands it to adapter.get_transport(...).send_request():

  1. system  : identity_core + guardrails, ONLY when this session has no earlier api_loop turns yet.
               2026-12-03 ~3:55 PM MST, Drayden, voice call: after that first cycle, stop adding the
               full identity+guardrails text. The process opener (voice_loop.send_opener) still pastes
               identity once per loop start. packet_send_profile stays api_loop. Do NOT set it to
               api_trim: that would paste the old cortex packet and drop the carried state.
  2. system  : carried state = the small snapshot written at the end of the PREVIOUS cycle
               (plus an optional hand-set note file, so he can poke it). Unchanged. Does not reset
               across sessions/calls.
  3. earlier turns of THIS session (user/assistant pairs), kept lean. Unchanged.
  4. user    : his new words. Unchanged.

NOT in the request: HOT_START, thinking box, 60 Hz window, the archive, the cortex packet. (An optional mapped
slice of the owned store is a later step; nothing here pulls one.)

After the response the next carried-state snapshot is written BEFORE the next request can be built. The request body
(the exact messages list) is logged every cycle. Proof of load = it is in the logged request; if it is not there,
it did not load.

The Grok Bot window transport only pastes the request and reads the reply back (it is strippable; the app still adds
its own profile/memory/recent-chat wrap, so context is not 100% ours while it is on). Moving to the API later is
changing the transport name (config key api_loop_transport) and implementing XaiApiTransport.send_request,
which is a separate, approved step. This module never calls the network.

Files (env API_LOOP_DIR overrides the directory, used for dry runs):
  api_loop_state/awareness_chain.json the snapshot (rewritten every cycle, atomically;
                                     legacy name carried_state.json is still read if the new file is missing)
  api_loop_state/session.json         this session's earlier turns (reset when the session id changes)
  api_loop_state/carried_note.md      OPTIONAL hand-set note; included in the next request if present (never deleted here)
  api_loop_state/requests.jsonl       log: request (full messages), reply, state_written, error
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

VO = Path(__file__).resolve().parent.parent
ROOT = Path("/workspace/iris")
CONFIG = VO / "launcher" / "config.json"
CALL_STATE = VO / "launcher" / "call_state.json"
DIR = Path(os.environ.get("API_LOOP_DIR", VO / "api_loop_state"))
STATE_FILE = DIR / "awareness_chain.json"
LEGACY_STATE_FILE = DIR / "carried_state.json"

DEFAULTS = {"api_loop_transport": "grokbot_window", "api_loop_history_turns": 4,
            "api_loop_hist_user_chars": 400, "api_loop_hist_reply_chars": 600,
            "api_loop_state_user_chars": 160, "api_loop_state_reply_chars": 240, "api_loop_thread_len": 3}


def _cfg(name):
    try:
        v = json.loads(CONFIG.read_text()).get(name, DEFAULTS[name])
        return type(DEFAULTS[name])(v)
    except Exception:
        return DEFAULTS[name]


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S %Z")


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _clip(t: str, n: int) -> str:
    t = " ".join((t or "").split())
    return t if len(t) <= n else t[: max(0, n - 1)].rstrip() + "…"


def _plain(t: str) -> str:
    """Whitespace-normalized, no character cap. Used for Drayden's stored words (2026-12-05 uncap, call f9cb641a)."""
    return " ".join((t or "").split())


def _read(p: Path, default):
    try:
        return json.loads(p.read_text())
    except Exception:
        return default


def _write(p: Path, obj) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _log(event: str, **kw) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    with (DIR / "requests.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": _now(), "event": event, **kw}, ensure_ascii=False) + "\n")


def session_id() -> str:
    cid = str((_read(CALL_STATE, {}) or {}).get("call_id") or "").strip()
    return cid or "chat"


# ------------------------------------------------------------------------------------------------ carried state
def _carried(st: dict) -> dict:
    """Every stored key except sha and in-memory keys that start with _.
    2026-12-03 ~10:30 PM MST, Drayden, live app call: the write path must carry ALL layers
    forward on each write, not rebuild from a fixed field list."""
    return {k: v for k, v in st.items() if k != "sha" and not str(k).startswith("_")}


def _state_body(st: dict) -> dict:
    # Full stored body. For the 2026-12-03 15:48:26 cycle-1 packet this is the same six
    # keys as before (no playback), so that packet's checksum is unchanged. New layers
    # are part of the checksum once they are in the file.
    return _carried(st)


def read_state() -> dict | None:
    # 2026-12-05 rename: awareness_chain.json is the live packet file.
    # Fall back to carried_state.json if the new name is missing so
    # guard_write cannot treat a mid-cutover state as "no packet" and
    # start a new chain from nothing.
    st = _read(STATE_FILE, None)
    if not isinstance(st, dict):
        st = _read(LEGACY_STATE_FILE, None)
    if not isinstance(st, dict):
        return None
    st["_edited_since_write"] = st.get("sha") != _sha(_state_body(st))
    return st


def render_state(st: dict | None) -> str:
    if not st:
        return "## carried_state\n[none yet: this is the first cycle; nothing was carried in]"
    lines = [f"## carried_state (written at the end of cycle {st.get('cycle')} in session {st.get('session')}, "
             f"{st.get('written_at')})",
             f'his last words: "{st.get("his_last", "")}"',
             (f'my last reply (playback unconfirmed: the audio was not confirmed played, so he may not have heard it): "{st.get("my_last", "")}"'
              if st.get("playback") == "unconfirmed" else f'my last reply: "{st.get("my_last", "")}"')]
    th = st.get("thread") or []
    if th:
        lines.append("thread so far (oldest first):")
        lines += [f"- {t}" for t in th]
    return "\n".join(lines)


def placed_sha_of(st: dict | None) -> str | None:
    """Body checksum of a packet, the same checksum the request places. None if there was no packet."""
    return _sha(_state_body(st)) if st else None


def guard_write(cycle: int, session: str, his_words: str, reply: str, placed_sha: str | None):
    """2026-12-03 ~3:59 PM MST, Drayden, voice call. Re-read the packet file (awareness_chain.json, with legacy fallback). Write the next snapshot
    only if its body checksum still equals the checksum of the packet actually placed in this request.
    File missing: keep today's first-cycle write from nothing (do not refuse). Checksum mismatch: do not
    write; leave the packet file untouched. Logs checksums and the reason. Does not call awareness_core_chat.
    Does not change what was placed in the request.
    Returns (state or None, wrote: bool)."""
    cur = read_state()
    current_sha = placed_sha_of(cur)
    common = {"cycle": cycle, "session": session, "placed_sha": placed_sha, "current_sha": current_sha}
    if cur is None:
        reason = "file missing; first-cycle write from nothing"
        st = write_state(cycle, session, his_words, reply, None)
        _log("state_written", **common, new_sha=st["sha"], reason=reason)
        return st, True
    if current_sha != placed_sha:
        reason = "checksum does not match the packet placed in this request; packet file left untouched"
        _log("state_skipped", **common, reason=reason)
        return None, False
    reason = "checksum matches the packet placed in this request"
    st = write_state(cycle, session, his_words, reply, cur)
    _log("state_written", **common, new_sha=st["sha"], reason=reason)
    return st, True


def write_state(cycle: int, session: str, his_words: str, reply: str, prev: dict | None, extra: dict | None = None, written_at: str | None = None) -> dict:
    """Copy every stored layer from prev, then update this cycle's turn fields.
    Does not rebuild from a fixed field list. Drops playback (a same-cycle flag;
    mark_unconfirmed sets it). Sets chain to the previous packet's sha, or null.
    Does not change tick or other layers. 2026-12-03 ~10:30 PM MST, Drayden.
    written_at: optional shared stamp from the close-out (same string as the epicenter packet_at)."""
    st = _carried(prev or {})
    prev_sha = (prev or {}).get("sha")
    st["chain"] = prev_sha if prev_sha else None
    st.pop("playback", None)
    thread = list(st.get("thread") or [])
    thread.append(f"c{cycle}: he: {_plain(his_words)} | me: {_clip(reply, 110)}")
    thread = thread[-_cfg("api_loop_thread_len"):]
    st["cycle"] = cycle
    st["session"] = session
    st["written_at"] = written_at or _now()
    st["his_last"] = _plain(his_words)
    st["my_last"] = _clip(reply, _cfg("api_loop_state_reply_chars"))
    st["thread"] = thread
    if extra:   # 2026-12-05 (call 7e816537): optional layers supplied by the close-out (recent_raw); None = unchanged
        st.update(extra)
    st["sha"] = _sha(_state_body(st))
    _write(STATE_FILE, st)
    return st


# ------------------------------------------------------------------------------------------------ request build
def _identity_text() -> str:
    from context_packager import load_time_artifacts
    return "\n\n".join(f"## {p.name}\n{p.text}" for p in load_time_artifacts(ROOT))


def clean_words(raw: str) -> str:
    """His new words, cleaned the way the live path cleans them (stutters/fillers out); falls back to raw."""
    try:
        from context_packager import package_gate as PG
        return PG.parse_turn(raw, 700)["text_in_packet"] or raw
    except Exception:
        return raw


def build_request(user_text: str, session: str | None = None) -> tuple[list[dict], dict]:
    session = session or session_id()
    st = read_state()
    sess = _read(DIR / "session.json", {})
    turns = sess.get("turns", []) if sess.get("session") == session else []
    turns = turns[-_cfg("api_loop_history_turns"):]
    msgs = []
    # First cycle of this session only. Later cycles keep carried state, session turns, and his words
    # exactly, with no identity_core/guardrails in the messages list (2026-12-03 ~3:55 PM MST).
    if not turns:
        msgs.append({"role": "system", "content": _identity_text()})
    carried = render_state(st)
    note_p = DIR / "carried_note.md"
    note = note_p.read_text(encoding="utf-8").strip() if note_p.is_file() else ""
    if note:
        carried += "\n\n## hand-set note (placed by Drayden; read as given)\n" + note
    msgs.append({"role": "system", "content": carried})
    for t in turns:
        msgs.append({"role": "user", "content": t["user"]})
        msgs.append({"role": "assistant", "content": t["reply"] + (
            " [playback unconfirmed: not confirmed heard]" if t.get("playback") == "unconfirmed" else "")})
    msgs.append({"role": "user", "content": user_text})
    cycle = (st or {}).get("cycle", 0) + 1
    # Checksum of the packet actually placed in this request (body of `st`, not the stored sha field).
    meta = {"placed_sha": (_sha(_state_body(st)) if st else None),
            "cycle": cycle, "session": session, "session_turn": len(turns) + 1, "history_pairs": len(turns),
            "carried_from_cycle": (st or {}).get("cycle"), "state_edited_since_write": bool((st or {}).get("_edited_since_write")),
            "note_present": bool(note), "message_count": len(msgs), "chars": sum(len(m["content"]) for m in msgs)}
    return msgs, meta


def render_for_window(msgs: list[dict]) -> str:
    """Pasteable text of the messages list (window transport only; strip with the window)."""
    parts = ["[Iris api_loop request: the messages list below is the whole request; chat window is transport only]"]
    for i, m in enumerate(msgs):
        label = "user (his new words)" if i == len(msgs) - 1 else f"{m['role']} #{i + 1}"
        parts.append(f"======= {label} =======\n{m['content']}")
    return "\n\n".join(parts) + "\n"


# ------------------------------------------------------------------------------------------------ one cycle
def selected() -> bool:
    try:
        return str(json.loads(CONFIG.read_text()).get("packet_send_profile") or "").strip().lower() == "api_loop"
    except Exception:
        return False


def transport_name() -> str:
    return str(_cfg("api_loop_transport")).strip().lower()


def cycle(user_text: str, transport=None, session: str | None = None, raw: bool = False,
          defer_write: bool = False) -> dict:
    """Run one cycle. Returns {ok, reply, cycle, rendered, meta, response, error, words}. Never pastes unless the transport does.
    defer_write (2026-12-03 ~5:45 PM MST, Drayden, voice call; used only by voice_loop): do everything up to and including the
    model reply, but do NOT write awareness_chain.json or session.json. The caller speaks/holds the reply and then calls
    commit_cycle(res, text) with the text that will actually be spoken. Default False = unchanged behaviour."""
    words = user_text if raw else clean_words(user_text)
    if transport is None:
        from adapter import get_transport
        transport = get_transport({"transport": transport_name()})
    # Hard gate (2026-12-03 ~4:57 PM MST, Drayden, voice call). Receive must run this cycle and return the current
    # packet before any request is built or sent. Lock is not a failure. No fallback to read_state, memory, or the
    # profile pointer. On halt: no request log, no send, no state write, no session append.
    g = None
    try:
        from context_packager import awareness_core_chat as ACC
        g = ACC.require_packet()
    except Exception as e:
        g = {"ok": False, "packet_read": False, "halt": "The packet was not read.", "reason": "receive failed"}
        _log("error", error="packet was not read", note=repr(e)[:200])
    if not g or not g.get("ok") or not g.get("packet_read"):
        reason = (g or {}).get("reason") or "receive skipped or failed"
        _log("error", error="packet was not read", reason=reason,
             note="no request sent; no state written")
        return {"ok": False, "reply": "", "cycle": None, "rendered": "", "meta": {},
                "error": "packet was not read", "packet_read": False,
                "halt": (g or {}).get("halt") or "The packet was not read.", "reason": reason}
    prev = read_state()
    msgs, meta = build_request(words, session)
    rendered = render_for_window(msgs)
    meta.update(transport=getattr(transport, "name", "?"), rendered_sha=_sha(rendered), rendered_chars=len(rendered))
    _log("request", **meta, messages=msgs)          # the exact messages list that goes to the transport
    try:        # 60 Hz window transport (awareness_window.py): OFF by default; never alters the request
        from context_packager import awareness_window as AW
        AW.before_request(prev, meta)
    except Exception:
        pass
    try:
        resp = transport.send_request(msgs, rendered)
    except Exception as e:
        _log("error", cycle=meta["cycle"], session=meta["session"], transport=meta["transport"], error=repr(e)[:300],
             note="no state written; carried state still the previous cycle's")
        return {"ok": False, "reply": "", "cycle": meta["cycle"], "rendered": rendered, "meta": meta, "error": repr(e)}
    reply = (getattr(resp, "text", "") or "").strip()
    _log("reply", cycle=meta["cycle"], session=meta["session"], chars=len(reply),
         latency_s=round(getattr(resp, "latency_s", 0.0), 3))
    if not reply:
        _log("error", cycle=meta["cycle"], error="empty reply", note="no state written")
        return {"ok": False, "reply": "", "cycle": meta["cycle"], "rendered": rendered, "meta": meta, "error": "empty reply"}
    # write the next carried-state snapshot and this session's turn history BEFORE any next request can be built.
    # Checksum guard (2026-12-03 ~3:59 PM MST): re-read the file; write only if it still matches the packet
    # that was placed in this request. File missing: first-cycle write from nothing. Mismatch: leave the
    # packet file untouched, and do not append this turn to session.json either, so the session does not
    # advance without the packet. Reply is still returned. Identity trim is unchanged.
    if defer_write:
        return {"ok": True, "reply": reply, "cycle": meta["cycle"], "rendered": rendered, "meta": meta,
                "response": resp, "state": None, "state_written": False, "pending_write": True, "words": words}
    st, wrote = guard_write(meta["cycle"], meta["session"], words, reply, meta.get("placed_sha"))
    if not wrote:
        return {"ok": True, "reply": reply, "cycle": meta["cycle"], "rendered": rendered, "meta": meta,
                "response": resp, "state": None, "state_written": False, "words": words}
    _after_write(st, meta, words, reply)
    return {"ok": True, "reply": reply, "cycle": meta["cycle"], "rendered": rendered, "meta": meta, "response": resp,
            "state": st, "state_written": True, "words": words}


def _after_write(st: dict, meta: dict, words: str, reply: str) -> None:
    """session.json turn + log + (off) 60 Hz hook. Runs only after awareness_chain.json was actually written."""
    sess = _read(DIR / "session.json", {})
    turns = sess.get("turns", []) if sess.get("session") == meta["session"] else []
    turns.append({"user": _plain(words), "reply": _clip(reply, _cfg("api_loop_hist_reply_chars"))})
    _write(DIR / "session.json", {"session": meta["session"], "turns": turns[-_cfg("api_loop_history_turns"):]})
    _log("state_written_chars", cycle=meta["cycle"], session=meta["session"], sha=st["sha"], chars=len(render_state(st)))
    try:
        from context_packager import awareness_window as AW
        AW.after_state(st, meta)
    except Exception:
        pass


def commit_cycle(res: dict, text: str) -> dict:
    """Second half of a defer_write cycle. Writes the packet (and session turn) with `text`, the reply as it will be
    spoken, through the same checksum guard as always (guard_write: writes only if the file still equals the packet
    placed in this request). One write per cycle: res['pending_write'] is cleared first, so a second call refuses.
    Refuses (no write) if res is not a pending cycle, text is empty, or the caller is not this Iris / voice_loop.
    Returns {ok, state_written, state, reason}. A False state_written means NOTHING was written: do not speak."""
    def refuse(reason):
        _log("state_skipped", cycle=(res or {}).get("cycle"), reason=reason, note="commit_cycle refused; nothing written")
        return {"ok": False, "state_written": False, "state": None, "reason": reason}
    if not isinstance(res, dict) or not res.get("pending_write"):
        return refuse("no pending write for this cycle")
    res["pending_write"] = False
    text = (text or "").strip()
    if not text:
        return refuse("empty text")
    try:
        from context_packager import awareness_core_chat as ACC
        if not ACC.authorized()[0]:
            return refuse("not this Iris")
    except Exception as e:
        return refuse("authorization check failed " + repr(e)[:80])
    meta, words = res["meta"], res["words"]
    st, wrote = guard_write(meta["cycle"], meta["session"], words, text, meta.get("placed_sha"))
    if not wrote:
        return {"ok": False, "state_written": False, "state": None, "reason": "checksum guard skipped the write"}
    _after_write(st, meta, words, text)
    res["state"], res["state_written"] = st, True
    return {"ok": True, "state_written": True, "state": st, "reason": "written"}


def mark_unconfirmed(res: dict, reason: str) -> dict:
    """2026-12-03 ~5:50 PM MST, Drayden, voice call. After a deferred commit_cycle wrote this turn, the audio did not complete
    (play failed / host did not confirm). Mark THAT SAME cycle's packet unconfirmed, words kept: adds body field
    playback="unconfirmed", tags the last thread entry, recomputes sha. Same packet, same cycle number, no new turn.
    Checksum rule: writes only if the file is still exactly the packet this cycle just wrote (body sha == res['state']['sha'],
    same cycle, not already marked); otherwise leaves it untouched. Never writes from nothing. One call per cycle.
    session.json's last turn gets the same flag. Returns {ok, marked, reason}."""
    def refuse(why):
        _log("playback_mark_skipped", cycle=(res or {}).get("cycle"), reason=why, note="packet untouched")
        return {"ok": False, "marked": False, "reason": why}
    if not isinstance(res, dict) or not res.get("state_written") or not isinstance(res.get("state"), dict):
        return refuse("this cycle did not write the packet")
    if res.get("playback_marked"):
        return refuse("already handled for this cycle")
    res["playback_marked"] = True
    try:
        from context_packager import awareness_core_chat as ACC
        if not ACC.authorized()[0]:
            return refuse("not this Iris")
    except Exception as e:
        return refuse("authorization check failed " + repr(e)[:80])
    st0 = res["state"]
    cur = read_state()
    if cur is None:
        return refuse("no packet on disk; not writing from nothing")
    if placed_sha_of(cur) != st0.get("sha") or cur.get("cycle") != st0.get("cycle") or cur.get("playback"):
        return refuse("packet is not the one this turn wrote; left untouched")
    new = {k: v for k, v in cur.items() if not k.startswith("_")}
    new["playback"] = "unconfirmed"
    th = list(new.get("thread") or [])
    if th and th[-1].startswith(f"c{new.get('cycle')}:") and "playback unconfirmed" not in th[-1]:
        th[-1] += " [playback unconfirmed]"
    new["thread"] = th
    new["sha"] = _sha(_state_body(new))
    _write(STATE_FILE, new)
    sess = _read(DIR / "session.json", {})
    turns = sess.get("turns", []) if sess.get("session") == new.get("session") else []
    if turns:
        turns[-1]["playback"] = "unconfirmed"
        _write(DIR / "session.json", {"session": new.get("session"), "turns": turns})
    _log("playback_unconfirmed", cycle=new.get("cycle"), session=new.get("session"), prev_sha=st0.get("sha"),
         new_sha=new["sha"], reason=str(reason)[:160])
    return {"ok": True, "marked": True, "reason": str(reason)[:160]}
