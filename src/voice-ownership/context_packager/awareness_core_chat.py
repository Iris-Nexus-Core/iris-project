"""awareness_core_chat: chat-side receive/commit for THIS Iris's Awareness Core (IRI-144, 2026-12-03, Drayden t3722u).

The Awareness Core is the chain of the carried packet as it progresses. It is NOT this file, NOT IDENTITY_CORE.md,
NOT the 60 Hz window. The packet lives in api_loop_state/awareness_chain.json (written only by api_loop.write_state; legacy name carried_state.json is still read if the new file is missing).
This helper is how a typed-chat turn of the Iris agent 4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82 takes the packet in and,
only if it truly received it, writes the changed packet back.

  receive()  -> reads the current packet; reports sha/cycle/session/written_at, lock, rendered text. None file -> says none.
  commit(received_sha, his_words, reply) -> writes the next packet ONLY if (a) no live call holds the chain and
                (b) received_sha still equals the file's current body sha (nothing moved since receive) and
                (c) a packet was actually received (no file / no sha => refuse; chat never starts a chain).
  status()   -> same as receive but logs nothing.

Live-call lock (call wins): any `voice_loop.py run` process alive, OR launcher/call_state.json phase in
(starting, ready, stopping) or want == running, OR call_state.json present but unreadable (fail closed).
Missing call_state.json = no call. Checked again inside the write lock, right before writing.

Never: sends/pastes anything, calls api_loop.cycle, starts voice_loop, touches awareness_window / 60 Hz, config, or the
Grok Bot app. Log: <state dir>/awareness_core_chat.jsonl (sha + reason only, never the packet body).
Env API_LOOP_DIR (read by api_loop at import) points a dry run at another dir.
CLI: python3 awareness_core_chat.py receive | commit --sha SHA --his "words" --reply "text"
Chat-into-chain (2026-12-05, Drayden t4110u): receive() also returns a read-only `chat_carry` status (bookmark, pending
stretches); commit() takes optional chat_* layers from chat_closeout.py. See CHAT_CLOSEOUT_README.md.
"""
from __future__ import annotations

import fcntl
import json
import os
import sys
import time
from pathlib import Path

VO = Path(__file__).resolve().parent.parent
if str(VO) not in sys.path:
    sys.path.insert(0, str(VO))
from context_packager import api_loop as AL  # noqa: E402

AGENT = "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"   # this Iris only
CALL_STATE = AL.CALL_STATE
CHAT_SESSION = "chat"
BUSY_PHASES = ("starting", "ready", "stopping")


def _caller_id() -> str:
    return (os.environ.get("CURSOR_CONVERSATION_ID") or "").strip()


def _is_voice_loop_self() -> bool:
    """True only when this process IS the real launcher/voice_loop.py (run or inject): the interpreter's script argument
    (first non-option argument after argv[0]) resolves exactly to that file. A script that merely ends in the same
    name, a copy elsewhere, or the path passed as some other script's/`-c` argument is not enough.
    2026-12-03 ~5:45 PM MST: tightened from "any argv element" to "the script argument" because a foreign conversation
    id may now pass on this check (see authorized()).
    """
    loop = (VO / "launcher" / "voice_loop.py").resolve()
    try:
        a = Path("/proc/self/cmdline").read_bytes().decode(errors="ignore").split("\0")
        cwd = Path("/proc/self/cwd").resolve()
    except Exception:
        return False
    script = next((x for x in a[1:] if x and not x.startswith("-")), None)
    if not script or Path(script).name != "voice_loop.py":
        return False
    cands = [Path(script)]
    if not Path(script).is_absolute():
        cands.append(cwd / script)
    for c in cands:
        try:
            if c.resolve() == loop:
                return True
        except Exception:
            continue
    return False


def authorized() -> tuple[bool, str, str]:
    """2026-12-03 ~5:02 PM MST, Drayden, voice call. Only this Iris, or the Iris voice_loop process, may use
    receive/status/commit. Other bots and other processes are refused before the packet is read or written.
    2026-12-03 ~5:45 PM MST fix: the real call launcher (box_launch_listener -> callctl -> voice_loop) inherits the
    listener's environment, so voice_loop can carry a CURSOR_CONVERSATION_ID that is not this agent. The process
    that IS the exact resolved launcher/voice_loop.py is therefore allowed whatever that id is. No pid and no
    conversation id is whitelisted. Any other process with a set id that is not this agent is still refused.
    This is an environment and process-name check, not a cryptographic one.
    """
    cid = _caller_id()
    if cid == AGENT:
        return True, cid, "this Iris agent"
    if _is_voice_loop_self():
        return True, "voice_loop", "iris voice_loop"
    if cid:
        return False, cid, "caller is not this Iris"
    return False, "unset", "caller is not this Iris"


def _unauthorized(where: str) -> dict:
    _, cid, why = authorized()
    _log("refuse", reason="not this Iris; packet not read or written", caller=cid, where=where, agent=cid)
    return {"ok": False, "packet": None, "sha": None, "written": False, "authorized": False,
            "reason": "not this Iris; packet was not read", "caller": cid}


def _loop_pids() -> list[int]:
    out = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit() or int(d.name) == os.getpid():
            continue
        try:
            a = (d / "cmdline").read_bytes().decode(errors="ignore").split("\0")
        except Exception:
            continue
        if any(x.endswith("voice_loop.py") for x in a) and "run" in a:
            out.append(int(d.name))
    return out


def lock() -> dict:
    """{locked: bool, why: str}. Live call wins; fail closed on an unreadable call_state."""
    pids = _loop_pids()
    if pids:
        return {"locked": True, "why": f"voice_loop running pid(s) {pids}"}
    if Path(CALL_STATE).exists():
        try:
            st = json.loads(Path(CALL_STATE).read_text())
        except Exception as e:
            return {"locked": True, "why": f"call_state unreadable ({e!r}); failing closed"}
        if st.get("phase") in BUSY_PHASES or st.get("want") == "running":
            return {"locked": True, "why": f"call_state phase={st.get('phase')} want={st.get('want')} call={st.get('call_id')}"}
    return {"locked": False, "why": "no voice_loop process and call_state not live"}


def _log(event: str, **kw) -> None:
    AL.DIR.mkdir(parents=True, exist_ok=True)
    with (AL.DIR / "awareness_core_chat.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": AL._now(), "event": event, "agent": AGENT, **kw}, ensure_ascii=False) + "\n")


def _body_sha(st: dict | None) -> str | None:
    return AL._sha(AL._state_body(st)) if st else None


def status() -> dict:
    if not authorized()[0]:
        return _unauthorized("status")
    st = AL.read_state()
    lk = lock()
    if not st:
        return {"packet": None, "sha": None, "locked": lk["locked"], "lock_why": lk["why"],
                "rendered": AL.render_state(None), "note": "no awareness_chain.json: nothing to receive; chat must not invent one"}
    return {"packet": True, "sha": _body_sha(st), "cycle": st.get("cycle"), "session": st.get("session"),
            "written_at": st.get("written_at"), "edited_since_write": bool(st.get("_edited_since_write")),
            "locked": lk["locked"], "lock_why": lk["why"], "rendered": AL.render_state(st),
            "recent_raw": st.get("recent_raw")}


def receive() -> dict:
    if not authorized()[0]:
        r = _unauthorized("receive")
        r.update(locked=None, lock_why=None, rendered=None, result="refused")
        return r
    r = status()
    # 2026-12-05 (Drayden, call 7e816537): two-way linkage check. A mismatch is a visible flag
    # only; it never refuses the receive. Pre-link state is "unlinked", not a mismatch.
    link = {"linkage": "unlinked", "linkage_flag": None}
    try:
        _core = str(Path(AL.ROOT) / "core")
        if _core not in sys.path:
            sys.path.insert(0, _core)
        import epicenter_closeout as EC
        link = EC.check_linkage(AL.read_state() if r.get("packet") else None)
    except Exception as e:  # noqa: BLE001
        link = {"linkage": "check_failed", "linkage_flag": "linkage check failed: " + repr(e)[:160]}
    r["linkage"] = link.get("linkage")
    if link.get("linkage_flag"):
        r["linkage_flag"] = link["linkage_flag"]
    # 2026-12-05 (Drayden t4110u): read-only chat-carry status (bookmark, pending/queued stretches). Never writes.
    try:
        from context_packager import chat_closeout as CCO
        r["chat_carry"] = CCO.status_brief()
    except Exception as e:  # noqa: BLE001
        r["chat_carry"] = {"error": "chat carry status failed: " + repr(e)[:160]}
    log_kw = dict(sha=r["sha"], cycle=r.get("cycle"), session=r.get("session"), locked=r["locked"],
                  result="packet" if r["packet"] else "none", linkage=r["linkage"])
    if r.get("linkage_flag"):
        log_kw["linkage_flag"] = r["linkage_flag"]
    _log("receive", **log_kw)
    return r


HALT_TEXT = "The packet was not read."


def require_packet() -> dict:
    """2026-12-03 ~4:57 PM MST, Drayden, voice call. Hard gate: receive must run, and must return the current packet.
    A live-call lock is not a failure. The lock only blocks commit. receive still returns the packet while locked.
    Does not write the packet, does not call api_loop.cycle, does not paste, does not read the profile or IDENTITY_CORE
    as a fallback. Fail closed if receive raises or returns no packet.
    """
    try:
        r = receive()
    except Exception as e:
        _log("gate_halt", reason="receive failed", error=repr(e)[:200])
        return {"ok": False, "packet_read": False, "halt": HALT_TEXT, "reason": "receive failed"}
    if r.get("authorized") is False:
        _log("gate_halt", reason=r.get("reason") or "not this Iris", caller=r.get("caller"),
             locked=r.get("locked"))
        return {"ok": False, "packet_read": False, "halt": HALT_TEXT, "reason": r.get("reason") or "not this Iris"}
    if not r.get("packet"):
        _log("gate_halt", reason="receive did not return the current packet", sha=r.get("sha"),
             locked=r.get("locked"))
        return {"ok": False, "packet_read": False, "halt": HALT_TEXT, "reason": "no packet"}
    return {"ok": True, "packet_read": True, "receive": r}


def commit(received_sha: str | None, his_words: str, reply: str, layers: dict | None = None) -> dict:
    """layers (2026-12-05 ~2:35 PM MST, Drayden t4110u, chat-into-chain build): optional extra packet layers from
    chat_closeout.py (e.g. chat_carry). Only keys that start with "chat_" are accepted; anything else refuses before
    any read or write. They are added to the same write as recent_raw. Default None = unchanged behaviour. The rule
    is unchanged: authorized, received sha given, no live call, sha still matches."""
    def refuse(reason, **kw):
        _log("refuse", reason=reason, received_sha=received_sha, **kw)
        return {"ok": False, "written": False, "reason": reason, **kw}
    if not authorized()[0]:
        return _unauthorized("commit")
    if not received_sha:
        return refuse("no received sha: chat did not receive a packet this turn; chat never starts a chain")
    if layers is not None:
        bad = [k for k in (layers or {}) if not str(k).startswith("chat_")] if isinstance(layers, dict) else ["(not a dict)"]
        if bad:
            return refuse("extra layers must be a dict of chat_* keys only; refused " + ", ".join(map(str, bad))[:160])
    AL.DIR.mkdir(parents=True, exist_ok=True)
    with (AL.DIR / ".awareness_core_chat.lock").open("w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        lk = lock()
        if lk["locked"]:
            return refuse("live call holds the chain: " + lk["why"], current_sha=_body_sha(AL.read_state()))
        cur = AL.read_state()
        if not cur:
            return refuse("no packet on disk; nothing to continue")
        cur_sha = _body_sha(cur)
        if cur_sha != received_sha:
            return refuse("chain moved since receive (sha mismatch); not overwriting", current_sha=cur_sha)
        cyc = int(cur.get("cycle") or 0) + 1
        # 2026-12-05 (Drayden, call 7e816537): the close-out rebuilds the epicenter (full Iris text) and carries a bounded
        # recent_raw section in the packet. Runs only here, after the auth, lock and sha checks above, inside the write
        # lock. A failure never blocks the commit: the packet is written without the new section (old one carries on).
        extra, ep_note = None, "not refreshed"
        stamp = AL._now()  # one shared stamp for the epicenter back-pointer and the packet written_at
        try:
            _core = str(Path(AL.ROOT) / "core")
            if _core not in sys.path:
                sys.path.insert(0, _core)
            import epicenter_closeout as EC
            extra = {"recent_raw": EC.build_for_packet(his_words, reply, cyc, prev_sha=received_sha, stamp=stamp)}
            ep_note = f"refreshed sha={extra['recent_raw']['epicenter_sha']} bytes={extra['recent_raw']['epicenter_bytes']}"
        except Exception as e:  # noqa: BLE001
            ep_note = "epicenter refresh failed: " + repr(e)[:160]
        if layers:
            extra = dict(extra or {})
            extra.update(layers)
        st = AL.write_state(cyc, CHAT_SESSION, his_words, reply, cur, extra=extra, written_at=stamp)
        _log("write", received_sha=received_sha, new_sha=st["sha"], cycle=st["cycle"], session=CHAT_SESSION, epicenter=ep_note,
             layers=sorted(layers) if layers else None)
        return {"ok": True, "written": True, "cycle": st["cycle"], "sha": st["sha"], "prev_sha": received_sha}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("receive")
    c = sub.add_parser("commit")
    c.add_argument("--sha", default=None)
    c.add_argument("--his", required=True)
    c.add_argument("--reply", required=True)
    a = ap.parse_args()
    print(json.dumps(receive() if a.cmd == "receive" else commit(a.sha, a.his, a.reply), ensure_ascii=False, indent=1))
