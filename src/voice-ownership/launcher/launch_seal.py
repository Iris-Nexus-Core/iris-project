"""Sealed box-launch messages over ntfy.sh (2026-12-01). Stdlib only; the SAME file runs on the PC and the box.
Same encrypt-and-sign scheme as jobs/audio-cortex/cortex_seal.py, keyed from features_token.txt, but with its own
labels ("box-launch ..."), so it cannot open or forge the audio pipe's or the helper's messages. ntfy sees random bytes."""
import base64, hashlib, hmac, json, os, time, urllib.request

NTFY_BASE = "https://ntfy.sh"
MAX_AGE_S = 120


def _k(token, label):
    return hmac.new(token.encode(), label, hashlib.sha256).digest()


def topic(token):
    return "iris-bl-" + _k(token, b"box-launch topic v1").hex()[:40]


def _ks(ke, nonce, n):
    return b"".join(hmac.new(ke, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest() for i in range((n + 31) // 32))


def seal(token, obj):
    pt = json.dumps(obj, separators=(",", ":")).encode()
    nonce = os.urandom(16)
    ke, km = _k(token, b"box-launch enc v1"), _k(token, b"box-launch mac v1")
    ct = bytes(a ^ b for a, b in zip(pt, _ks(ke, nonce, len(pt))))
    return base64.urlsafe_b64encode(nonce + ct + hmac.new(km, nonce + ct, hashlib.sha256).digest()[:16]).decode()


def unseal(token, msg, max_age=MAX_AGE_S):
    try:
        raw = base64.urlsafe_b64decode(msg.strip().encode())
    except Exception:
        return None
    if len(raw) < 33:
        return None
    nonce, ct, tag = raw[:16], raw[16:-16], raw[-16:]
    ke, km = _k(token, b"box-launch enc v1"), _k(token, b"box-launch mac v1")
    if not hmac.compare_digest(tag, hmac.new(km, nonce + ct, hashlib.sha256).digest()[:16]):
        return None
    try:
        obj = json.loads(bytes(a ^ b for a, b in zip(ct, _ks(ke, nonce, len(ct)))))
    except Exception:
        return None
    return obj if abs(time.time() - float(obj.get("t", 0))) <= max_age else None


def publish(token, obj, timeout=10):
    obj = dict(obj, t=time.time(), id=os.urandom(6).hex())
    req = urllib.request.Request(f"{NTFY_BASE}/{topic(token)}", data=seal(token, obj).encode(), method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= r.status < 300
