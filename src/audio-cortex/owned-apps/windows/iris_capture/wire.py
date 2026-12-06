"""Wire protocol for the owned apps = the sibling's wire protocol v1 (jobs/audio-cortex/browser_ingest.py docstring),
reused exactly, plus two OPTIONAL auth fields that the sibling server ignores today. Kept in one module so any later
change to v1 is made here only.

  connect   wss://<host>/ws            (no ticket in the URL; no Origin header is sent by this client)
  1 client  {"type":"auth","ticket":"v1.<exp>.<nonce>.<hmac>","client":"owned_app.windows/0.1.0 mic",
             "source":"owned_app.windows","stream":"mic"|"outbound"}           <- source/stream = EXTENSION (A1)
  2 server  {"type":"ready","v":1,"accepting":bool,"reason":str,"format":{..},...}; later {"type":"state",...}
  3 client  {"type":"capture","aec":bool,"ns":bool,"agc":bool,"sample_rate_in":int}  before audio;
            {"type":"capture_stop"} when the device is released
  4 client  {"type":"tping","c":<epoch ms>} -> server {"type":"tpong","c":..,"s":<server epoch ms>};
            client reports {"type":"clock","offset_ms":x,"rtt_ms":y} (min-RTT sample of the last 8)
  5 client  BINARY <uint32 LE seq><float64 LE client epoch ms of first sample><int16 LE mono 16 kHz> (320 samples)
  close codes: 4400 auth required, 4401 unauthorized (do NOT reconnect), 4409 busy (retry), 4410 replaced (do NOT
  reconnect; another client of the same source took over)
"""
import json
import struct
import time

V = 1
HDR = struct.Struct("<Id")          # identical to browser_ingest.HDR
STREAMS = ("mic", "outbound")
PATH = "/ws"
FATAL_CLOSE = {4401: "unauthorized", 4410: "replaced"}


def ws_url(base):
    base = base.rstrip("/").replace("https://", "wss://").replace("http://", "ws://")
    return base if base.endswith(PATH) else base + PATH


def auth(ticket, source, stream, app_version):
    assert stream in STREAMS
    return json.dumps({"type": "auth", "ticket": ticket, "client": f"{source}/{app_version} {stream}",
                       "source": source, "stream": stream})


def capture(sample_rate_in, aec=False, ns=False, agc=False, **extra):
    # Native WASAPI / AudioRecord(VOICE_RECOGNITION) capture has no echo cancellation, so aec is reported false.
    return json.dumps(dict({"type": "capture", "aec": bool(aec), "ns": bool(ns), "agc": bool(agc),
                            "sample_rate_in": int(sample_rate_in)}, **extra))


def capture_stop():
    return json.dumps({"type": "capture_stop"})


def tping(now_ms=None):
    return json.dumps({"type": "tping", "c": now_ms if now_ms is not None else time.time() * 1000.0})


def pack_frame(seq, cap_t_s, pcm):
    return HDR.pack(seq & 0xFFFFFFFF, float(cap_t_s) * 1000.0) + pcm


def unpack_frame(msg):
    seq, c_ms = HDR.unpack_from(msg, 0)
    return seq, c_ms, bytes(msg[HDR.size:])


def parse(text):
    try:
        m = json.loads(text)
    except ValueError:
        return None
    return m if isinstance(m, dict) and isinstance(m.get("type"), str) else None


class Clock:
    """Min-RTT clock offset estimate (server minus client), same rule as the page's uplink.js."""

    def __init__(self):
        self.samples = []

    def pong(self, m, now_ms=None):
        now = now_ms if now_ms is not None else time.time() * 1000.0
        rtt = now - float(m["c"])
        off = float(m["s"]) - (float(m["c"]) + rtt / 2)
        self.samples = (self.samples + [(rtt, off)])[-8:]
        best = min(self.samples)
        return {"type": "clock", "offset_ms": best[1], "rtt_ms": best[0]}
