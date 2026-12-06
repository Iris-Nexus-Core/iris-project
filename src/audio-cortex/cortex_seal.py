"""Sealed hand-off of the PC capture host's public address and short-lived pull ticket, over ntfy.sh.

Created 2026-11-27, about 6:50 PM MST (America/Phoenix), Drayden, voice call 7af6abd8. Stdlib only (runs on the PC and the
box). Same scheme as the audio pipe's af_common.py (encrypt-and-sign with keys derived from the features token) but its OWN
topic and key labels ("cortex-pull ..."), so this channel, the audio pipe's address posts and the helper's commands cannot
unlock or forge each other. ntfy.sh only ever sees random bytes. The token never leaves the two machines.
Nothing here logs a ticket or the token."""
import base64
import hashlib
import hmac
import json
import os
import time
import urllib.request

NTFY_BASE = "https://ntfy.sh"
MAX_AGE_S = 300


def _k(token, label):
    return hmac.new(token.encode(), label, hashlib.sha256).digest()


def topic(token):
    # IRIS_CORTEX_SEAL_LABEL (e.g. "speaker") gives a second host its own topic, so two hosts never overwrite each other.
    lab = os.environ.get("IRIS_CORTEX_SEAL_LABEL")
    return "iris-cp-" + _k(token, b"cortex-pull topic v1" + (b" " + lab.encode() if lab else b"")).hex()[:40]


def seal(token, obj):
    pt = json.dumps(obj, separators=(",", ":")).encode()
    nonce = os.urandom(16)
    ke, km = _k(token, b"cortex-pull enc v1"), _k(token, b"cortex-pull mac v1")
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
    ke, km = _k(token, b"cortex-pull enc v1"), _k(token, b"cortex-pull mac v1")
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
    req = urllib.request.Request(f"{NTFY_BASE}/{topic(token)}", data=seal(token, obj).encode(), method="POST", headers={"Cache": "yes"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= r.status < 300


def latest(token, timeout=10, since="15m", max_age=MAX_AGE_S):
    """Newest valid sealed descriptor {type: cortex-pull|cortex-pull-stop, url, pull_ticket, t} or None."""
    req = urllib.request.Request(f"{NTFY_BASE}/{topic(token)}/json?poll=1&since={since}")
    best = None
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for line in r.read().decode("utf-8", "ignore").splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            obj = unseal(token, m.get("message", ""), max_age=max_age) if m.get("event") == "message" else None
            if obj and obj.get("type") in ("cortex-pull", "cortex-pull-stop") and (best is None or obj["t"] > best["t"]):
                best = obj
    return best if best and best.get("type") == "cortex-pull" and best.get("url") and (best.get("pull_ticket") or max_age > MAX_AGE_S) else None


# --- pull tickets the box can mint itself (2026-11-27 8:2x PM MST) --------------------------------------------------
# Why: the PC's ntfy publishes hit HTTP 429 (daily cap), so the box could not receive a fresh ticket and lost the pull
# link at 7:47 PM. A pull ticket is now derived from the features token that both machines already share (same trust
# as the audio door), so the box needs ntfy only to learn the tunnel address, and that address may be hours old.
import hmac as _hmac, hashlib as _hashlib, secrets as _secrets


def _pull_key(token):
    return _k(token, b"cortex-pull ticket v1")


def mint_pull_ticket(token, ttl_s=1800, now=None):
    exp = int((now or time.time()) + ttl_s)
    body = f"v1.{exp}.{_secrets.token_hex(8)}"
    return f"{body}.{_hmac.new(_pull_key(token), body.encode(), _hashlib.sha256).hexdigest()[:32]}"


def verify_pull_ticket(token, ticket, now=None):
    try:
        v, exp, nonce, mac = str(ticket).split(".")
        if v != "v1" or int(exp) < (now or time.time()):
            return False
        body = f"{v}.{exp}.{nonce}"
    except ValueError:
        return False
    want = _hmac.new(_pull_key(token), body.encode(), _hashlib.sha256).hexdigest()[:32]
    return _hmac.compare_digest(mac, want)
