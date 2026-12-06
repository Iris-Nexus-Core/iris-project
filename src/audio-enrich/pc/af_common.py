"""Shared helpers for the audio-features sync (PC server + box poller). Stdlib only.

Built 2026-11-24 (about 11:45 PM MST), voice call 8d6121ae. Same URL hand-off scheme as the approved audio pipe
(audio-pipe/pipe_common.py, copied here rather than imported so the running pipe is never touched), but with its
OWN token (features_token.txt) and its own labels, so this channel and the audio pipe cannot unlock each other.
The tunnel address is posted to ntfy.sh encrypted and signed with keys derived from the token; without the token
ntfy.sh sees random bytes and nobody can forge an address. The token never leaves the two machines.
"""
import base64
import hashlib
import hmac
import json
import os
import time
import urllib.request

NTFY_BASE = "https://ntfy.sh"
MAX_AGE_S = 300
NAME_RE = r"^features-\d{8}-\d{6}\.jsonl$"


def _k(token, label):
    return hmac.new(token.encode(), label, hashlib.sha256).digest()


def topic(token):
    return "iris-af-" + _k(token, b"audio-features topic v1").hex()[:40]


def seal(token, obj):
    pt = json.dumps(obj, separators=(",", ":")).encode()
    nonce = os.urandom(16)
    ke, km = _k(token, b"audio-features enc v1"), _k(token, b"audio-features mac v1")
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
    ke, km = _k(token, b"audio-features enc v1"), _k(token, b"audio-features mac v1")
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
    req = urllib.request.Request(f"{NTFY_BASE}/{topic(token)}", data=seal(token, obj).encode(), method="POST",
                                 headers={"Cache": "yes"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= r.status < 300


def latest_url(token, timeout=10, since="15m"):
    """Newest valid sealed address on the topic, or None."""
    req = urllib.request.Request(f"{NTFY_BASE}/{topic(token)}/json?poll=1&since={since}")
    best = None
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for line in r.read().decode("utf-8", "ignore").splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            obj = unseal(token, m.get("message", "")) if m.get("event") == "message" else None
            if obj and obj.get("type") in ("features-start", "features-alive") and obj.get("url"):
                if best is None or obj["t"] > best["t"]:
                    best = obj
            elif obj and obj.get("type") == "features-stop":
                if best is None or obj["t"] > best["t"]:
                    best = obj
    return best["url"] if best and best.get("type") != "features-stop" else None
