"""Text-only channel, PC -> box, protocol v1 (built 2026-12-03 ~6:05 PM MST, Drayden's OK on the open call ~5:58 PM).

Separate from the audio path on purpose: its own PC port, its own route names, its own ticket key and its own
sealed-address topic. Nothing here imports or touches the PCM framing, FAN_HDR, the /pull gate or the fan-out.
BINARY MESSAGES ARE REFUSED on every route (close 4415), so a stray audio frame cannot be mistaken for text and
text can never reach an audio unpacker.

Routes on the PC text host (pc_text_host.py, default 127.0.0.1:8792, never 8790/8791):
  /up    the PC recognizer's sender (loopback only + local up-token)
         sender {"type":"auth","token":"<up token>","role":"up"}   host {"type":"ready","role":"up","v":1}
         sender {"type":"words","v":1,"seq":N,"kind":"partial"|"final","text":str,"words":[{"word","start","end"}],
                 "pc_unix_s":float}     (start/end = PC epoch seconds of the word; empty final = silence marker)
         host   {"type":"ack","seq":N}
  /text  the box dials here (through the PC's own quick tunnel for this port)
         box  {"type":"auth","ticket":"<text ticket>","role":"text"}  host {"type":"ready","role":"text","v":1,"last_seq":N}
         box  {"type":"hello","after_seq":N}   host resends buffered records with seq > N, then streams new ones
         host {"type":"words",...same as /up plus "host_unix_s"}
Close codes: 4400 auth required, 4401 unauthorized (do not reconnect), 4410 replaced, 4415 binary refused.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]  # cortex_seal.py: copied beside this file on the PC, one folder up on the box
import cortex_seal as SEAL  # noqa: E402

V = 1
DEFAULT_PORT = 8792
FORBIDDEN_PORTS = {8790, 8791, 18795, 18800, 18801}     # live audio host, speaker host, fan-outs
KINDS = ("partial", "final")
MAX_TEXT = 4000
MAX_WORDS = 400
SEAL_LABEL = b"text"
SEAL_TYPE = "cortex-text"
CLOSE = {"auth": 4400, "unauthorized": 4401, "replaced": 4410, "binary": 4415}


def check_port(port: int) -> int:
    port = int(port)
    if port in FORBIDDEN_PORTS:
        raise SystemExit(f"refusing port {port}: it belongs to the live audio path")
    return port


# ---- tickets: own key label, so a text ticket never opens /pull and a pull ticket never opens /text
def _key(token: str) -> bytes:
    return SEAL._k(token, b"cortex-text ticket v1")


def mint_ticket(token: str, ttl_s: int = 1800, now: float | None = None) -> str:
    body = f"t1.{int((now or time.time()) + ttl_s)}.{secrets.token_hex(8)}"
    return f"{body}.{hmac.new(_key(token), body.encode(), hashlib.sha256).hexdigest()[:32]}"


def verify_ticket(token: str, ticket, now: float | None = None) -> bool:
    try:
        v, exp, nonce, mac = str(ticket).split(".")
        if v != "t1" or int(exp) < (now or time.time()):
            return False
    except ValueError:
        return False
    want = hmac.new(_key(token), f"{v}.{exp}.{nonce}".encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(mac, want)


# ---- sealed address: own topic label and own message type (SEAL.latest only ever returns type cortex-pull)
def topic(token: str) -> str:
    return "iris-cp-" + SEAL._k(token, b"cortex-pull topic v1 " + SEAL_LABEL).hex()[:40]


def publish_address(token: str, url: str, timeout: int = 10):
    import urllib.request
    req = urllib.request.Request(f"{SEAL.NTFY_BASE}/{topic(token)}",
                                 data=SEAL.seal(token, {"type": SEAL_TYPE, "url": url}).encode(),
                                 method="POST", headers={"Cache": "yes"})
    urllib.request.urlopen(req, timeout=timeout).read()


def latest_address(token: str, since: str = "12h", max_age: float = 12 * 3600, timeout: int = 10):
    import urllib.request
    req = urllib.request.Request(f"{SEAL.NTFY_BASE}/{topic(token)}/json?poll=1&since={since}")
    best = None
    for ln in urllib.request.urlopen(req, timeout=timeout).read().decode().splitlines():
        try:
            obj = SEAL.unseal(token, json.loads(ln).get("message") or "", max_age=max_age)
        except Exception:
            obj = None
        if obj and obj.get("type") == SEAL_TYPE and obj.get("url") and (best is None or obj["t"] > best["t"]):
            best = obj
    return best["url"] if best else None


# ---- records
def validate_words(m: dict) -> dict | None:
    """Return a clean words record or None. Never raises."""
    try:
        if not isinstance(m, dict) or m.get("type") != "words" or int(m.get("v", 0)) != V:
            return None
        kind = m.get("kind")
        if kind not in KINDS:
            return None
        text = str(m.get("text") or "")[:MAX_TEXT].strip()
        words = []
        for w in (m.get("words") or [])[:MAX_WORDS]:
            words.append({"word": str(w["word"])[:80], "start": float(w["start"]), "end": float(w["end"])})
        return {"type": "words", "v": V, "seq": int(m["seq"]), "kind": kind, "text": text, "words": words,
                "pc_unix_s": float(m.get("pc_unix_s") or 0.0)}
    except (KeyError, TypeError, ValueError):
        return None


def to_box_record(rec: dict, box_unix_s: float) -> dict:
    """The same shape stream_box writes to words.jsonl (kind, box_unix_s, text, words[word,start,end,lag_s]),
    so the watcher / echo guard / voice loop read it unchanged. lag_s = box arrival - word end (includes the PC
    clock offset, same caveat as stream_box). Extra keys mark the source."""
    words = [{"word": w["word"], "start": w["start"], "end": w["end"],
              "lag_s": round(box_unix_s - w["end"], 3)} for w in rec.get("words") or []]
    return {"kind": rec["kind"], "box_unix_s": box_unix_s, "text": rec.get("text") or "", "words": words,
            "source": "pc_text", "pc_seq": rec["seq"], "pc_unix_s": rec.get("pc_unix_s")}
