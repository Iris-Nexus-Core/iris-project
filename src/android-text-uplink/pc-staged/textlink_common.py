"""Shared helpers for the text-only uplink (phone -> PC relay -> box). Stdlib only.

Reuses the audio pipe's conventions (see audio-pipe README): Bearer-token auth on the
WebSocket upgrade, hello/welcome with the receiver's last seq so the sender resends only
newer items, ping/pong every 5 s for clock offset and RTT, bye, and the sealed ntfy
hand-off sealing (seal/unseal below are copied from audio-pipe/pc-sender/pipe_common.py,
same algorithm, separate key labels, so this folder has no dependency on the audio pipe).

Text frame (a JSON text message, never binary, never audio):
    {"type": "text", "v": 1, "session": "<sid>", "track": "Phone", "seq": <int >= 0>,
     "sent_ms": <sender clock, Unix ms when the line was produced>, "text": "<= 4000 chars",
     "kind": "typed|scripted|asr"}         (kind is informational; "asr" is reserved for stage 2)
The relay forwards the frame unchanged and adds "relay_recv_ms" (relay clock) and
"phone_offset_ms" (sender clock minus relay clock, from its own pings).
Sequence numbers are per sender session and strictly increasing; any hop drops seq <= last.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

NTFY_BASE = "https://ntfy.sh"
MAX_AGE_S = 300                 # box watcher: only fresh announcements (it is subscribed live)
PHONE_MAX_AGE_S = 13 * 3600     # phone discovery: the relay re-announces every 6 h; ntfy.sh caches 12 h
PHONE_SINCE = "12h"             # how far back the phone polls the ntfy cache

try:
    TZ = ZoneInfo("America/Phoenix")
except Exception:  # Windows without the tzdata package; Phoenix has no DST, so UTC-7 is exact
    from datetime import timezone, timedelta
    TZ = timezone(timedelta(hours=-7), "MST")
MAX_TEXT = 4000
SID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
TRACK_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
KINDS = {"typed", "scripted", "asr"}
PING_S = 5.0


def now_ms() -> float:
    return time.time() * 1000.0


def iso(ms) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(float(ms) / 1000.0, TZ).isoformat(timespec="milliseconds")


def log(msg: str) -> None:
    print(f"{datetime.now(TZ).isoformat(timespec='milliseconds')}  {msg}", flush=True)


def load_token(path, check_mode: bool = True) -> str:
    p = Path(path)
    if check_mode and os.name == "posix" and p.stat().st_mode & 0o077:
        raise SystemExit(f"token file {p.name} permissions too open; expected 600")
    tok = p.read_text().strip()
    if len(tok) < 32:
        raise SystemExit(f"token file {p.name} missing or too short")
    return tok


def auth_ok(header_value: str, token: str) -> bool:
    return hmac.compare_digest((header_value or "").encode(), ("Bearer " + token).encode())


def validate_text(m: dict) -> str | None:
    """Return None if the frame is a valid text frame, else a short reason."""
    if m.get("type") != "text":
        return "not text"
    seq = m.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        return "bad seq"
    t = m.get("text")
    if not isinstance(t, str) or not t.strip() or len(t) > MAX_TEXT:
        return "bad text"
    if not TRACK_RE.match(str(m.get("track", ""))):
        return "bad track"
    if not isinstance(m.get("sent_ms"), (int, float)):
        return "bad sent_ms"
    if m.get("kind", "typed") not in KINDS:
        return "bad kind"
    return None


# ---- ntfy hand-off (same sealing as the audio pipe, separate topic label) ----
def topic(token: str) -> str:
    return "tl-" + hmac.new(token.encode(), b"text-uplink topic v1", hashlib.sha256).hexdigest()[:40]


def ntfy_base() -> str:
    # Overridable so tests can use a local fake on 127.0.0.1 instead of ntfy.sh.
    return os.environ.get("TEXTLINK_NTFY_BASE", NTFY_BASE).rstrip("/")


def publish(token: str, obj: dict, timeout=10) -> bool:
    import urllib.request
    obj = dict(obj, t=time.time())
    req = urllib.request.Request(f"{ntfy_base()}/{topic(token)}",
                                 data=seal(token, obj).encode(),
                                 method="POST", headers={"Cache": "yes"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= r.status < 300


def _k(token: str, label: bytes) -> bytes:
    return hmac.new(token.encode(), label, hashlib.sha256).digest()


def _ks(ke: bytes, nonce: bytes, n: int) -> bytes:
    return b"".join(hmac.new(ke, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest() for i in range((n + 31) // 32))


def seal(token: str, obj: dict) -> str:
    """Encrypt + sign with token-derived keys (HMAC-SHA256 keystream, 128-bit tag). Token never sent."""
    pt = json.dumps(obj, separators=(",", ":")).encode()
    nonce = os.urandom(16)
    ke, km = _k(token, b"text-uplink enc v1"), _k(token, b"text-uplink mac v1")
    ct = bytes(a ^ b for a, b in zip(pt, _ks(ke, nonce, len(pt))))
    tag = hmac.new(km, nonce + ct, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(nonce + ct + tag).decode()


def unseal(token: str, msg: str, max_age: float = MAX_AGE_S) -> dict | None:
    """Return the object, or None if forged, foreign, malformed, or older than max_age seconds."""
    try:
        raw = base64.urlsafe_b64decode(msg.strip().encode())
    except Exception:
        return None
    if len(raw) < 33:
        return None
    nonce, ct, tag = raw[:16], raw[16:-16], raw[-16:]
    ke, km = _k(token, b"text-uplink enc v1"), _k(token, b"text-uplink mac v1")
    if not hmac.compare_digest(tag, hmac.new(km, nonce + ct, hashlib.sha256).digest()[:16]):
        return None
    try:
        obj = json.loads(bytes(a ^ b for a, b in zip(ct, _ks(ke, nonce, len(ct)))))
    except Exception:
        return None
    try:
        age = time.time() - float(obj.get("t", 0))
    except Exception:
        return None
    if age > max_age or age < -120:          # allow 2 min of clock skew into the future
        return None
    return obj


# ---- phone-side discovery (what a phone app must do; see PHONE_DISCOVERY.md) ----
def fetch_announcements(token: str, since: str = PHONE_SINCE, timeout=20) -> list[dict]:
    """Poll the token's ntfy topic once (no long-lived subscription) and return every message that
    unseals with this token, oldest first. Foreign, forged or stale messages are silently dropped."""
    import urllib.request
    url = f"{ntfy_base()}/{topic(token)}/json?poll=1&since={since}"
    out = []
    with urllib.request.urlopen(url, timeout=timeout) as r:
        for raw in r:
            try:
                ev = json.loads(raw)
            except Exception:
                continue
            if ev.get("event") != "message":
                continue
            obj = unseal(token, ev.get("message", ""), PHONE_MAX_AGE_S)
            if obj and obj.get("type") in ("start", "stop") and SID_RE.match(str(obj.get("session", ""))):
                out.append(obj)
    out.sort(key=lambda o: float(o.get("t", 0)))
    return out


def current_start(announcements: list[dict]) -> dict | None:
    """Newest 'start' whose relay session has not since announced 'stop'. None = relay is down."""
    stopped = {}
    for o in announcements:
        if o["type"] == "stop":
            stopped[o["session"]] = max(stopped.get(o["session"], 0), float(o.get("t", 0)))
    best = None
    for o in announcements:
        if o["type"] != "start":
            continue
        url = str(o.get("url", ""))
        if not url.startswith(("wss://", "ws://127.0.0.1:")):
            continue
        if stopped.get(o["session"], -1) >= float(o.get("t", 0)):
            continue
        if best is None or float(o.get("t", 0)) >= float(best.get("t", 0)):
            best = o
    return best


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
