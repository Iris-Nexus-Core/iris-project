"""awareness_window: 60 Hz window transport for the Awareness Core, BUILT OFF (2026-12-03 3:1x PM MST, Drayden t3716u / t3713u).

What the Awareness Core is, in this build: the packet api_loop carries from cycle to cycle (api_loop_state/awareness_chain.json).
It is NOT IDENTITY_CORE.md and nothing here writes to it. The chain of that packet is what has to stay unbroken.

STEP ONE ONLY: HOLD. The window holds THE SAME packet (same body, same sha), published read-only from the loop's carried state.
  - The loop's awareness_chain.json stays the ONE source of truth in every state (ON, OFF, never attached).
  - The window cannot change the packet in this build. A window-side edit is never adopted: the check below notices the
    mismatch, logs it, and the loop re-publishes ITS packet over the slot. (Window-originated change = a later step.)
  - Not built: interrupt / unsolicited reply, memory-cortex noticing writes, mapping to the memory/context maps, any 60 Hz process
    wiring. The thinking box is not read, started or edited. IRI-109 stays respected: default OFF, nothing in the live context
    when OFF.

Switch: launcher/config.json -> "awareness_window_enabled" (default false; missing = false). Hot-read every cycle; no restart.
Flip it without a code edit:  python3 context_packager/awareness_window.py on | off | status   (edits only that one line).

Per cycle when ON (never raises, never alters the request):
  before the request: publish-if-absent (attach), else CHECK the held slot against the packet the request carries -> event window_check
                      {held_sha, request_sha, match, held_intact}; on any mismatch the loop's packet wins and is re-published (window_resync).
  after the state is written: publish the new packet (window_publish) so the window holds the same packet the next cycle will carry.
Per cycle when OFF: nothing is read, written or held. Only if the window had been attached, ONE window_detach is logged and the slot
  is marked released (its content is left as a last-held record, never used). The next request is built from awareness_chain.json exactly
  as it would be without this module, so OFF cannot drop, lag or fork the chain: the loop's packet was never anything but its own.
Files (under API_LOOP_DIR): window/awareness_window.json (held slot), window/window_events.jsonl (log)."""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from context_packager import api_loop as AL  # noqa: E402

CONFIG = AL.CONFIG
KEY = "awareness_window_enabled"


def enabled() -> bool:
    try:
        return json.loads(Path(CONFIG).read_text()).get(KEY, False) is True
    except Exception:
        return False


def _wdir() -> Path:
    return AL.DIR / "window"


def _slot() -> Path:
    return _wdir() / "awareness_window.json"


def _log(event: str, **kw) -> None:
    _wdir().mkdir(parents=True, exist_ok=True)
    with (_wdir() / "window_events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": AL._now(), "event": event, **kw}, ensure_ascii=False) + "\n")


def _held() -> dict | None:
    return AL._read(_slot(), None)


def _publish(st: dict, event: str, cycle: int | None) -> None:
    body = AL._state_body(st)
    slot = {"held": body, "sha": st.get("sha"), "released": False, "published_at": AL._now(),
            "note": "held copy of the loop's carried state; the loop's awareness_chain.json is the source of truth; never edit"}
    _wdir().mkdir(parents=True, exist_ok=True)
    AL._write(_slot(), slot)
    _log(event, cycle=cycle, sha=st.get("sha"))


def before_request(prev: dict | None, meta: dict) -> None:
    """Call after build_request. prev = carried state the request was built from. Never raises."""
    try:
        h = _held()
        if not enabled():
            if h and not h.get("released"):
                h["released"] = True
                h["released_at"] = AL._now()
                AL._write(_slot(), h)
                _log("window_detach", cycle=meta.get("cycle"), request_sha=(prev or {}).get("sha"),
                     note="OFF: slot marked released; request built from awareness_chain.json only")
            return
        if not prev:
            _log("window_check", cycle=meta.get("cycle"), match=None, note="no packet carried yet; nothing to hold")
            return
        if not h or h.get("released"):
            _publish(prev, "window_attach", meta.get("cycle"))
            _log("window_check", cycle=meta.get("cycle"), held_sha=prev.get("sha"), request_sha=prev.get("sha"),
                 match=True, held_intact=True, note="just attached from the loop's packet")
            return
        intact = h.get("sha") == AL._sha(AL._state_body({**(h.get("held") or {}), "sha": h.get("sha")}))
        match = h.get("sha") == prev.get("sha")
        _log("window_check", cycle=meta.get("cycle"), held_sha=h.get("sha"), request_sha=prev.get("sha"),
             match=match, held_intact=intact)
        if not (match and intact):
            _publish(prev, "window_resync", meta.get("cycle"))   # loop's packet wins; window edit/stale slot not adopted
    except Exception as e:  # the request is already built; nothing here may change it
        try:
            _log("window_error", where="before_request", error=repr(e)[:200])
        except Exception:
            pass


def after_state(st: dict, meta: dict) -> None:
    """Call after write_state. Never raises."""
    try:
        if enabled():
            _publish(st, "window_publish", meta.get("cycle"))
    except Exception as e:
        try:
            _log("window_error", where="after_state", error=repr(e)[:200])
        except Exception:
            pass


# Compatibility no-ops: api_loop.py also carries a second pair of hooks (reconcile / after_write, marked "IRI-143") that a parallel
# run of this same job added while this module was being written. This module does not use them; they are inert so they cannot error.
def reconcile(prev):
    return None


def after_write(st):
    return None


# ---------------------------------------------------------------------------------------------- the mid-call flip (CLI)
def set_flag(on: bool) -> bool:
    """Edit only the awareness_window_enabled line (adds it if absent); atomic; formatting kept. Returns new value."""
    p = Path(CONFIG)
    s = p.read_text()
    val = "true" if on else "false"
    if re.search(rf'"{KEY}"\s*:\s*(true|false)', s):
        s = re.sub(rf'("{KEY}"\s*:\s*)(true|false)', rf"\g<1>{val}", s, count=1)
    else:
        s = re.sub(r'(\n\s*"packet_send_profile"\s*:)', f'\n "{KEY}": {val},\\1', s, count=1)
    json.loads(s)                       # refuse to write anything that is not valid JSON
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(s)
    tmp.replace(p)
    return enabled()


def status() -> dict:
    h = _held()
    st = AL.read_state()
    return {"enabled": enabled(), "profile": json.loads(Path(CONFIG).read_text()).get("packet_send_profile"),
            "carried_sha": (st or {}).get("sha"), "carried_cycle": (st or {}).get("cycle"),
            "held_sha": (h or {}).get("sha"), "held_released": (h or {}).get("released"),
            "in_sync": bool(h and st and not h.get("released") and h.get("sha") == st.get("sha"))}


if __name__ == "__main__":
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if cmd in ("on", "off"):
        want = cmd == "on"
        now = set_flag(want)
        _log("toggle", to=cmd, enabled_now=now, via="cli")
        if now:                          # ON: the window receives the packet the next cycle would carry, right now
            st = AL.read_state()
            if st:
                _publish(st, "window_attach", None)
        else:                            # OFF: release the slot now (same as the next cycle would)
            h = _held()
            if h and not h.get("released"):
                h["released"] = True
                h["released_at"] = AL._now()
                AL._write(_slot(), h)
                _log("window_detach", cycle=None, note="OFF via cli; loop's awareness_chain.json is untouched")
    print(json.dumps(status(), indent=1))
