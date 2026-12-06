"""Sealed start/status commands for the audio-pipe PC helper.

Same token and seal style as pc/af_common.py (ntfy.sh, HMAC-derived topic, encrypt-and-sign),
but a different topic label so these commands cannot be mistaken for a tunnel-address post,
and a tunnel-address post cannot be mistaken for a start command.

Built 2026-11-27, about 4:58 PM MST, at Drayden's direction on voice call 7af6abd8.
The token never leaves the two machines and is never logged.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.request
import uuid

NTFY_BASE = "https://ntfy.sh"
MAX_AGE_S = 300
CMDS = ("start", "status", "call_end")


def _k(token, label):
    return hmac.new(token.encode(), label, hashlib.sha256).digest()


def topic(token):
    return "iris-apctl-" + _k(token, b"audio-pipe-control topic v1").hex()[:40]


def seal(token, obj):
    pt = json.dumps(obj, separators=(",", ":")).encode()
    nonce = os.urandom(16)
    ke, km = _k(token, b"audio-pipe-control enc v1"), _k(token, b"audio-pipe-control mac v1")
    ks = b"".join(hmac.new(ke, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest() for i in range((len(pt) + 31) // 32))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    tag = hmac.new(km, nonce + ct, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(nonce + ct + tag).decode()


def unseal(token, msg, max_age=MAX_AGE_S):
    try:
        raw = base64.urlsafe_b64decode(msg.strip().encode())
    except Exception:
        return None
    if len(raw) < 33:
        return None
    nonce, ct, tag = raw[:16], raw[16:-16], raw[-16:]
    ke, km = _k(token, b"audio-pipe-control enc v1"), _k(token, b"audio-pipe-control mac v1")
    if not hmac.compare_digest(tag, hmac.new(km, nonce + ct, hashlib.sha256).digest()[:16]):
        return None
    ks = b"".join(hmac.new(ke, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest() for i in range((len(ct) + 31) // 32))
    try:
        obj = json.loads(bytes(a ^ b for a, b in zip(ct, ks)))
    except Exception:
        return None
    if abs(time.time() - float(obj.get("t", 0))) > max_age:
        return None
    return obj


def publish(token, obj, timeout=10):
    obj = dict(obj, t=time.time())
    req = urllib.request.Request(
        f"{NTFY_BASE}/{topic(token)}",
        data=seal(token, obj).encode(),
        method="POST",
        headers={"Cache": "yes"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= r.status < 300


def cmd_payload(cmd, src="box-watchdog", nonce=None):
    if cmd not in CMDS:
        raise ValueError(f"unsupported cmd {cmd!r}")
    return {"type": "cmd", "cmd": cmd, "src": src, "nonce": nonce or uuid.uuid4().hex}


def publish_cmd(token, cmd, src="box-watchdog", timeout=10):
    payload = cmd_payload(cmd, src=src)
    publish(token, payload, timeout=timeout)
    return payload


def publish_status(token, status, timeout=10):
    payload = dict(status, type="helper-status")
    publish(token, payload, timeout=timeout)
    return payload


def latest_helper_status(token, timeout=8, since="5m"):
    """Newest valid helper-status on the topic, or None. Never returns the token or raw topic."""
    req = urllib.request.Request(f"{NTFY_BASE}/{topic(token)}/json?poll=1&since={since}")
    best = None
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for line in r.read().decode("utf-8", "ignore").splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            obj = unseal(token, m.get("message", "")) if m.get("event") == "message" else None
            if obj and obj.get("type") == "helper-status":
                if best is None or float(obj.get("t") or 0) > float(best.get("t") or 0):
                    best = obj
    return best
