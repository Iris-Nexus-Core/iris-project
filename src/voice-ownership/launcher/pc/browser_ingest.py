#!/usr/bin/env python3
"""Browser capture ingest (box side) for the audio cortex.  BrowserCaptureSource + SourceSelector + FrameFanout.

Created 2026-11-27, about 5:55 PM MST (America/Phoenix), at Drayden's direction on voice call 7af6abd8.
STAGED, NOT LIVE: config/audio_cortex.json ships active_source "pc_pipe" and browser_capture.enabled false, so this
server, when started, refuses to take any audio. It never touches the live PC pipe, receiver (18795) or recognizer.

What it does
  * Serves the thin capture page (web/) and a WebSocket (/ws) on 127.0.0.1:<listen_port>. A box-side cloudflared
    quick tunnel (cortex_tunnel.py) gives that port a public HTTPS address, which browsers need for the microphone.
  * Accepts int16 16 kHz mono PCM from Drayden's page ONLY when ALL of these hold (SourceSelector.state):
        browser_capture.enabled is true  AND  active_source == "browser"  AND  guest_here is false.
    Otherwise it answers "standby"/"paused" and the page never even opens the microphone.
  * Keeps a 30 s memory-only ring. If route_to_recognizer is true it also publishes the SAME fan-out wire format
    the receiver uses (<float64 LE cap epoch><uint32 LE count><int16 LE samples>) on a SIBLING port (fanout_port,
    default 18796). It never publishes on 18795, so it cannot interleave with the PC stream. With
    route_to_recognizer false (default) no fan-out port is even opened.
  * Raw audio is never written to disk. No voiceprints. Logs hold metadata only (never audio, tickets or the secret).

Wire protocol v1 (page / owned app -> box), over wss://<host>/ws
  1. client text  {"type":"auth","ticket":"<ticket>","client":"..."}          (ticket is never in the URL)
  2. server text  {"type":"ready","accepting":bool,"reason":str,"format":{...},"aec_default":bool,
                   "allow_aec_off":bool,"v":1}        later {"type":"state",...} whenever accepting/reason changes
  3. client text  {"type":"capture","aec":bool,"ns":bool,"agc":bool,"sample_rate_in":int}   before audio; and again
                   whenever the settings change; {"type":"capture_stop"} when the mic is released
  4. client text  {"type":"tping","c":<client epoch ms>} -> server {"type":"tpong","c":..,"s":<server epoch ms>}; the client
                   works out offset = server clock minus client clock (min-RTT sample) and reports
                   {"type":"clock","offset_ms":x,"rtt_ms":y}
  5. client BINARY <uint32 LE seq><float64 LE client epoch ms of first sample><int16 LE mono 16 kHz samples>
                   1..max_msg_samples samples (nominal 320 = 20 ms)
Tickets: "v1.<expiry epoch>.<nonce>.<hmac>" sealed with secrets/capture_secret.txt (HMAC-SHA256). `mint` makes one;
`rotate` replaces the secret and so revokes every ticket. Failed auths are slowed down.
One page at a time: a second connection is refused ("busy") while the first has sent anything in the last 5 s.

  python browser_ingest.py run        run the server (foreground)
  python browser_ingest.py status     one-line status of selector + local server
  python browser_ingest.py mint [ttl_s]   print a ticket (short-lived)
  python browser_ingest.py rotate     new secret, all tickets revoked
"""
from __future__ import annotations

import asyncio
import collections
import hmac
import hashlib
import json
import os
import secrets as _secrets
import struct
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from capture_source import CaptureSource, FRAME_FORMAT, FAN_HDR  # noqa: E402

CONFIG = Path(os.environ.get("IRIS_AUDIO_CORTEX_CONFIG") or "/workspace/iris/config/audio_cortex.json")
WEB = HERE / "web"
SECRET_PATH = Path(os.environ.get("IRIS_AUDIO_CORTEX_SECRET") or HERE / "secrets" / "capture_secret.txt")
LOG_PATH = Path(os.environ.get("IRIS_AUDIO_CORTEX_LOG") or HERE / "logs" / "browser_ingest.log")
STATUS_PATH = Path(os.environ.get("IRIS_AUDIO_CORTEX_STATUS") or "/dev/shm/iris-audio/browser_status.json")
HDR = struct.Struct("<Id")           # uint32 seq, float64 client epoch ms
SOURCES = ("pc_pipe", "browser", "owned_app", "pc_hosted_pull")
BUSY_SECONDS = 5.0

# keepalive: same 20 s ping / 60 s timeout as the rest of the audio pipe (config/audio_pipe_maintenance.json)
PING_KW = dict(ping_interval=20, ping_timeout=60)

DEFAULTS = {
    "active_source": "pc_pipe",
    "guest_config": "/workspace/iris/config/thinking_box.json",
    "browser_capture": {
        "enabled": False, "listen_host": "127.0.0.1", "listen_port": 18797,
        "route_to_recognizer": False, "fanout_port": 18796,
        "echo_cancellation_default": True, "allow_echo_cancel_off": True, "aec_off_also_disables_ns_agc": True,
        "ticket_ttl_seconds": 21600, "ring_seconds": 30.0, "max_msg_samples": 1600,
    },
    # PC-hosted capture host that the BOX dials out to and pulls from (added 2026-11-27 about 6:50 PM MST).
    "pc_hosted_pull": {"enabled": False, "route_to_recognizer": False, "fanout_port": 18800, "min_accept_interval_seconds": 1.0},
}


def load_config(path=None):
    p = Path(path or CONFIG)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    cfg = json.loads(json.dumps(DEFAULTS))
    for k, v in raw.items():
        if k in ("browser_capture", "pc_hosted_pull") and isinstance(v, dict):
            cfg[k].update(v)
        elif not k.startswith("_"):
            cfg[k] = v
    return cfg


def guest_here(cfg) -> bool:
    try:
        blk = json.loads(Path(cfg["guest_config"]).read_text(encoding="utf-8")).get("audio_enrich") or {}
        return blk.get("guest_here") is True
    except (OSError, ValueError):
        return True     # cannot read the switch -> treat as paused (fail closed)


def _atomic(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    os.replace(tmp, path)


def log(msg, path=None):
    p = Path(path or LOG_PATH)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S MST") + " | " + msg + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- tickets
def _secret(path=None, create=True):
    p = Path(path or SECRET_PATH)
    try:
        s = p.read_text().strip()
        if s:
            return s.encode()
    except OSError:
        pass
    if not create:
        return b""
    p.parent.mkdir(parents=True, exist_ok=True)
    s = _secrets.token_hex(32)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(s)
    return s.encode()


def _key(sec, scope):
    # scope "page" keeps the original key (existing tickets stay valid); other scopes use a derived key, so a pull
    # ticket cannot open a page connection and the other way round.
    return sec if scope == "page" else hmac.new(sec, b"scope:" + scope.encode(), hashlib.sha256).digest()


def mint_ticket(ttl_s, now=None, secret_path=None, scope="page"):
    exp = int((now or time.time()) + ttl_s)
    nonce = _secrets.token_hex(8)
    body = f"v1.{exp}.{nonce}"
    mac = hmac.new(_key(_secret(secret_path), scope), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}.{mac}"


def verify_ticket(ticket, now=None, secret_path=None, scope="page") -> bool:
    try:
        v, exp, nonce, mac = str(ticket).split(".")
        if v != "v1" or int(exp) < (now or time.time()):
            return False
    except ValueError:
        return False
    sec = _secret(secret_path, create=False)
    if not sec:
        return False
    good = hmac.new(_key(sec, scope), f"{v}.{exp}.{nonce}".encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(good, mac)


def rotate_secret(secret_path=None):
    p = Path(secret_path or SECRET_PATH)
    try:
        p.unlink()
    except OSError:
        pass
    _secret(p)


# ---------------------------------------------------------------- selector
class SourceSelector:
    """Exactly one active source. Pure read of config + the Guest switch; nothing is cached longer than a call."""

    def __init__(self, path=None):
        self.path = Path(path or CONFIG)

    def state(self):
        cfg = load_config(self.path)
        bc = cfg["browser_capture"]
        active = cfg.get("active_source")
        if active not in SOURCES:
            return {"accepting": False, "reason": "standby: unknown active_source (fail closed)", "active_source": active}
        if guest_here(cfg):
            return {"accepting": False, "reason": "paused: guest_here is on", "active_source": active}
        if not bc.get("enabled"):
            return {"accepting": False, "reason": "standby: browser capture is disabled", "active_source": active}
        if active != "browser":
            return {"accepting": False, "reason": f"standby: active source is {active}", "active_source": active}
        return {"accepting": True, "reason": "active", "active_source": active}

    def recognizer_port(self):
        cfg = load_config(self.path)
        return {"pc_pipe": 18795, "browser": int(cfg["browser_capture"]["fanout_port"]), "owned_app": None,
                "pc_hosted_pull": int(cfg["pc_hosted_pull"]["fanout_port"])}.get(cfg.get("active_source"))

    def set_active(self, name):
        """Flip the selector (one writer, atomic). Refuses unknown or unimplemented sources. Does NOT start or stop any
        process and does NOT re-point the recognizer; see route_plan()."""
        if name not in SOURCES:
            raise ValueError(f"unknown source {name!r}; choose one of {SOURCES}")
        if name == "owned_app":
            raise ValueError("owned_app is not implemented")
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        raw["active_source"] = name
        _atomic(self.path, raw)

    def route_plan(self):
        cfg = load_config(self.path)
        a = cfg.get("active_source")
        steps = []
        if a == "browser":
            steps = ["browser_capture.enabled must be true", "browser_capture.route_to_recognizer must be true (opens the sibling fan-out)",
                     f"restart the recognizer with --fan-port {cfg['browser_capture']['fanout_port']} (manual, not done by this code)",
                     "teach the PC-pipe watchdog that silence on the PC pipe is expected (it still watches 18795)"]
        elif a == "pc_pipe":
            steps = ["recognizer stays on 18795 (current live setup)"]
        return {"active_source": a, "recognizer_port": self.recognizer_port(), "steps": steps}


# ---------------------------------------------------------------- memory ring and fan-out
class Ring:
    """Memory-only ring of (cap_t, pcm) frames."""

    def __init__(self, seconds=30.0):
        self.seconds = float(seconds)
        self.q = collections.deque()
        self.samples = 0

    def push(self, cap_t, pcm):
        self.q.append((cap_t, pcm))
        self.samples += len(pcm) // 2
        limit = int(self.seconds * FRAME_FORMAT.sample_rate)
        while self.samples > limit and self.q:
            _, old = self.q.popleft()
            self.samples -= len(old) // 2

    def clear(self):
        self.q.clear()
        self.samples = 0

    def seconds_held(self):
        return self.samples / FRAME_FORMAT.sample_rate


class FrameFanout:
    """Sibling of the receiver's Fanout (same wire format, localhost only, lagging client dropped). Runs on the
    ingest's own loop. Never bound to 18795."""

    def __init__(self, host, port, max_queue=250):
        self.host, self.port, self.max_queue = host, port, max_queue
        self.clients = {}
        self.paused = False
        self.server = None
        self.stats = {"sent_msgs": 0, "dropped_clients": 0, "ever_connected": 0}

    async def start(self):
        if int(self.port) == 18795:
            raise ValueError("refusing to bind the PC pipe's fan-out port 18795")
        self.server = await asyncio.start_server(self._client, self.host, self.port)

    async def stop(self):
        for q in list(self.clients.values()):
            q.put_nowait(None) if not q.full() else None
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def _client(self, reader, writer):
        q = asyncio.Queue(maxsize=self.max_queue)
        self.clients[writer] = q
        self.stats["ever_connected"] += 1
        try:
            while True:
                msg = await q.get()
                if msg is None:
                    break
                writer.write(msg)
                await writer.drain()
                self.stats["sent_msgs"] += 1
        except Exception:
            pass
        finally:
            self.clients.pop(writer, None)
            try:
                writer.close()
            except Exception:
                pass

    def publish(self, cap_t, pcm):
        if self.paused or not self.clients:
            return
        msg = FAN_HDR.pack(float(cap_t), len(pcm) // 2) + pcm
        for w, q in list(self.clients.items()):
            if q.full():
                self.stats["dropped_clients"] += 1
                self.clients.pop(w, None)
                while not q.empty():
                    q.get_nowait()
                q.put_nowait(None)
            else:
                q.put_nowait(msg)

    def set_paused(self, paused):
        self.paused = paused
        if paused:
            for q in self.clients.values():
                while not q.empty():
                    q.get_nowait()


# ---------------------------------------------------------------- the source
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/main.js": ("main.js", "text/javascript; charset=utf-8"),
    "/capture_source.js": ("capture_source.js", "text/javascript; charset=utf-8"),
    "/uplink.js": ("uplink.js", "text/javascript; charset=utf-8"),
    "/worklet.js": ("worklet.js", "text/javascript; charset=utf-8"),
}
SEC_HEADERS = [
    ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "microphone=(self)"),
    ("Content-Security-Policy", "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'unsafe-inline'; worker-src 'self' blob:; frame-ancestors 'none'"),
]


class BrowserCaptureSource(CaptureSource):
    name = "browser"

    def __init__(self, config_path=None, secret_path=None, status_path=None, log_path=None, gate=None, pull_handler=None):
        super().__init__()
        self.config_path = Path(config_path or CONFIG)
        self.secret_path = secret_path
        self.status_path = Path(status_path or STATUS_PATH)
        self.log_path = log_path
        # gate: anything with .state() -> {"accepting","reason","active_source"}. Default is the config selector; the
        # PC-hosted host passes a PullGate (accept only while the box is pulling and says accepting).
        self.selector = gate or SourceSelector(self.config_path)
        self.pull_handler = pull_handler
        self.ring = Ring(30.0)
        self.fanout = None
        self.loop = None
        self.thread = None
        self.server = None
        self.ready = threading.Event()
        self.stop_evt = None
        self.running = False
        self.active_ws = None
        self.last_rx = 0.0
        self.capturing = False
        self.cap = {}
        self.clock = None
        self.fail_count = 0
        self.last_state = None
        self.stats = {"connections": 0, "auth_fail": 0, "busy": 0, "frames": 0, "bytes": 0, "gaps": 0, "bad": 0,
                      "dropped_not_accepting": 0, "last_seq": None, "last_cap_t": None, "lat_ms": collections.deque(maxlen=200)}
        self.port = None
        self._st, self._st_t = {"accepting": False, "reason": "starting", "active_source": None}, 0.0

    def _log(self, m):
        log(m, self.log_path)

    # --- CaptureSource
    def start(self):
        if self.running:
            return
        self.thread = threading.Thread(target=lambda: asyncio.run(self._main()), name="browser-ingest", daemon=True)
        self.thread.start()
        if not self.ready.wait(10):
            raise RuntimeError("browser ingest did not start")

    def stop(self):
        if self.loop and self.stop_evt:
            self.loop.call_soon_threadsafe(self.stop_evt.set)
        if self.thread:
            self.thread.join(10)

    def status(self):
        lat = sorted(self.stats["lat_ms"])
        st = self.selector.state()
        return {"source": self.name, "running": self.running, "capturing": self.capturing and st["accepting"],
                "frame_format": self.frame_format.as_dict(), "accepting": st["accepting"], "reason": st["reason"],
                "active_source": st["active_source"], "client_connected": self.active_ws is not None,
                "aec": self.cap.get("aec"), "ns": self.cap.get("ns"), "agc": self.cap.get("agc"),
                "sample_rate_in": self.cap.get("sample_rate_in"), "clock": self.clock,
                "frames": self.stats["frames"], "bytes": self.stats["bytes"], "gaps": self.stats["gaps"],
                "bad_messages": self.stats["bad"], "dropped_not_accepting": self.stats["dropped_not_accepting"],
                "connections": self.stats["connections"], "auth_fail": self.stats["auth_fail"], "busy_refused": self.stats["busy"],
                "last_frame_age_s": (time.time() - self.last_rx) if self.last_rx else None,
                "last_audio_t": self.last_rx or None,
                "latency_ms_p50": lat[len(lat) // 2] if lat else None,
                "latency_ms_p95": lat[int(len(lat) * 0.95) - 1] if len(lat) > 1 else None,
                "ring_seconds": round(self.ring.seconds_held(), 2),
                "fanout": None if self.fanout is None else dict(self.fanout.stats, port=self.fanout.port, clients=len(self.fanout.clients), paused=self.fanout.paused),
                "port": self.port}

    # --- server
    async def _main(self):
        from websockets.asyncio.server import serve
        self.loop = asyncio.get_running_loop()
        self.stop_evt = asyncio.Event()
        cfg = load_config(self.config_path)
        bc = cfg["browser_capture"]
        self.ring = Ring(bc["ring_seconds"])
        if bc.get("route_to_recognizer"):
            self.fanout = FrameFanout(bc["listen_host"], int(bc["fanout_port"]))
            await self.fanout.start()
        self.on_frames(self._to_sinks)
        self.server = await serve(self._handler, bc["listen_host"], int(bc["listen_port"]), process_request=self._process_request,
                                  compression=None, max_size=1 << 16, **PING_KW)
        self.port = self.server.sockets[0].getsockname()[1]
        self.running = True
        self._log(f"ingest up on {bc['listen_host']}:{self.port}; selector: {self.selector.state()['reason']}; fanout: {'on ' + str(bc['fanout_port']) if self.fanout else 'off'}")
        self.ready.set()
        tick = asyncio.create_task(self._ticker())
        await self.stop_evt.wait()
        tick.cancel()
        self.server.close()
        await self.server.wait_closed()
        if self.fanout:
            await self.fanout.stop()
        self.ring.clear()
        self.running = False
        self._write_status()
        self._log("ingest stopped")

    def _to_sinks(self, cap_t, pcm):
        self.ring.push(cap_t, pcm)
        if self.fanout:
            self.fanout.publish(cap_t, pcm)

    def _write_status(self):
        try:
            _atomic(self.status_path, dict(self.status(), t=time.time()))
        except OSError:
            pass

    async def _ticker(self):
        while True:
            await asyncio.sleep(1.0)
            st = self.selector.state()
            if not st["accepting"]:
                self.ring.clear()
                if self.fanout:
                    self.fanout.set_paused(True)
            elif self.fanout and self.fanout.paused:
                self.fanout.set_paused(False)
            key = (st["accepting"], st["reason"])
            if key != self.last_state:
                if self.last_state is not None:
                    self._log(f"state -> {st['reason']}")
                self.last_state = key
                ws = self.active_ws
                if ws is not None:
                    try:
                        await ws.send(json.dumps(self._state_msg("state", st)))
                    except Exception:
                        pass
            self._write_status()
            await self._call_end_flag()

    async def _call_end_flag(self):
        # PC host only: the helper drops a CALL_END file when the box says the call is over; tell the open page, then clear it.
        fp = os.environ.get("IRIS_AUDIO_CORTEX_CALL_END_FLAG")
        if not fp or not Path(fp).exists():
            return
        ws = self.active_ws
        try:
            Path(fp).unlink()
        except OSError:
            pass
        if ws is not None:
            try:
                await ws.send(json.dumps({"type": "call_end"}))
                self._log("call end: told the open page to close")
            except Exception:
                pass

    def _state_msg(self, typ, st):
        bc = load_config(self.config_path)["browser_capture"]
        return {"type": typ, "v": 1, "accepting": st["accepting"], "reason": st["reason"], "format": self.frame_format.as_dict(),
                "aec_default": bool(bc["echo_cancellation_default"]), "allow_aec_off": bool(bc["allow_echo_cancel_off"]),
                "aec_off_also_disables_ns_agc": bool(bc["aec_off_also_disables_ns_agc"])}

    def _process_request(self, conn, request):
        path = request.path.split("?", 1)[0]
        if path == "/ws" or (path in ("/pull", "/play") and self.pull_handler):   # /play: 2026-12-01 return line
            origin, host = request.headers.get("Origin"), request.headers.get("Host")
            if origin and host and origin.split("://", 1)[-1] != host:
                return conn.respond(HTTPStatus.FORBIDDEN, "cross-origin websocket refused\n")
            return None     # proceed with the handshake
        if path == "/healthz":
            r = conn.respond(HTTPStatus.OK, "ok\n")
            r.headers["Cache-Control"] = "no-store"
            # 2026-11-27 11:41 PM MST (call 36357d6c): ticket-free last-frame stamp for the box supervisor.
            if self.last_rx:
                r.headers["X-Iris-Last-Audio"] = f"{self.last_rx:.3f}"
                r.headers["X-Iris-Frames"] = str(int(self.stats.get("frames") or 0))
            return r
        if path == "/audio-stamp":
            body = json.dumps({"last_audio_t": self.last_rx or None,
                               "frames": int(self.stats.get("frames") or 0),
                               "gaps": int(self.stats.get("gaps") or 0)}).encode()
            r = conn.respond(HTTPStatus.OK, "")
            r.body = body
            r.headers["Content-Type"] = "application/json"
            r.headers["Cache-Control"] = "no-store"
            r.headers["Content-Length"] = str(len(body))
            return r
        ent = STATIC.get(path)
        if not ent:
            return conn.respond(HTTPStatus.NOT_FOUND, "not found\n")
        try:
            body = (WEB / ent[0]).read_bytes()
        except OSError:
            return conn.respond(HTTPStatus.NOT_FOUND, "not found\n")
        r = conn.respond(HTTPStatus.OK, "")
        r.body = body
        for h in ("Content-Type", "Content-Length"):
            del r.headers[h]
        r.headers["Content-Type"] = ent[1]
        r.headers["Content-Length"] = str(len(body))
        for k, v in SEC_HEADERS:
            r.headers[k] = v
        return r

    async def _handler(self, ws):
        if ws.request.path.split("?", 1)[0] in ("/pull", "/play") and self.pull_handler:
            return await self.pull_handler(ws, play=ws.request.path.split("?", 1)[0] == "/play")
        # 1. auth
        try:
            raw = await asyncio.wait_for(ws.recv(), 5)
            msg = json.loads(raw) if isinstance(raw, str) else {}
        except Exception:
            await ws.close(4400, "auth required")
            return
        if msg.get("type") != "auth" or not verify_ticket(msg.get("ticket"), secret_path=self.secret_path):
            self.stats["auth_fail"] += 1
            self.fail_count += 1
            self._log("auth refused")
            await asyncio.sleep(min(5.0, 0.5 * self.fail_count))      # slow down guessing
            await ws.close(4401, "unauthorized")
            return
        self.fail_count = 0
        # 2. one page at a time
        if self.active_ws is not None and time.time() - self.last_rx < BUSY_SECONDS:
            self.stats["busy"] += 1
            await ws.close(4409, "busy")
            return
        old = self.active_ws
        self.active_ws = ws
        self.last_rx = time.time()
        self.capturing = False
        self.cap = {}
        self.stats["connections"] += 1
        self._log(f"page connected ({str(msg.get('client', ''))[:40]})")
        if old is not None:
            try:
                await old.close(4410, "replaced")
            except Exception:
                pass
        try:
            await ws.send(json.dumps(self._state_msg("ready", self.selector.state())))
            async for m in ws:
                self.last_rx = time.time()
                if isinstance(m, (bytes, bytearray)):
                    self._on_frame(bytes(m))
                else:
                    reply = self._on_text(m)
                    if reply:
                        await ws.send(reply)
        except Exception as e:
            self._log(f"page connection ended: {type(e).__name__}")
        finally:
            if self.active_ws is ws:
                self.active_ws = None
                self.capturing = False
                self.cap = {}
                self.clock = None
                self.ring.clear()          # dropped on disconnect, like the PC pipe
                self._log("page disconnected; ring cleared")

    def _on_text(self, raw):
        try:
            m = json.loads(raw)
        except ValueError:
            self.stats["bad"] += 1
            return
        t = m.get("type")
        bc = load_config(self.config_path)["browser_capture"]
        if t == "capture":
            aec = m.get("aec") is not False
            if not aec and not bc.get("allow_echo_cancel_off"):
                self.stats["bad"] += 1
                self._log("refused: echo cancellation off is not allowed by config")
                return
            prev = self.cap.get("aec")
            self.cap = {"aec": aec, "ns": m.get("ns") is not False, "agc": m.get("agc") is not False,
                        "sample_rate_in": int(m.get("sample_rate_in") or 0)}
            self.capturing = True
            self.stats["last_seq"] = None
            if prev is None or prev != aec:
                self._log(f"capture started/changed: echo cancellation {'ON' if aec else 'OFF (room audio and speaker output captured)'}")
        elif t == "capture_stop":
            self.capturing = False
            self._log("capture stopped by page (mic released)")
        elif t == "tping":
            try:
                return json.dumps({"type": "tpong", "c": m["c"], "s": time.time() * 1000.0})
            except KeyError:
                self.stats["bad"] += 1
        elif t == "clock":
            try:
                self.clock = {"offset_ms": float(m["offset_ms"]), "rtt_ms": float(m["rtt_ms"])}
            except (KeyError, TypeError, ValueError):
                self.stats["bad"] += 1
        else:
            self.stats["bad"] += 1

    def _state_cached(self, max_age=0.25):
        now = time.time()
        if now - self._st_t > max_age:
            self._st, self._st_t = self.selector.state(), now
        return self._st

    def _on_frame(self, b):
        st = self._state_cached()
        if not st["accepting"] or not self.capturing:
            self.stats["dropped_not_accepting"] += 1
            return
        if len(b) < HDR.size + 2 or (len(b) - HDR.size) % 2:
            self.stats["bad"] += 1
            return
        n = (len(b) - HDR.size) // 2
        if n > 1600:
            self.stats["bad"] += 1
            return
        seq, c_ms = HDR.unpack_from(b)
        pcm = b[HDR.size:]
        recv_t = time.time()
        dur = n / FRAME_FORMAT.sample_rate
        cap_t = recv_t - dur
        if self.clock is not None:
            est = (c_ms + self.clock["offset_ms"]) / 1000.0
            if abs(est - recv_t) < 30.0:
                cap_t = est
        last = self.stats["last_seq"]
        if last is not None and seq != (last + 1) & 0xFFFFFFFF:
            self.stats["gaps"] += 1
        self.stats["last_seq"] = seq
        self.stats["frames"] += 1
        self.stats["bytes"] += len(b)
        self.stats["last_cap_t"] = cap_t
        self.stats["lat_ms"].append((recv_t - (cap_t + dur)) * 1000.0)
        self._emit(cap_t, pcm)


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "mint":
        ttl = float(argv[1]) if len(argv) > 1 else load_config()["browser_capture"]["ticket_ttl_seconds"]
        print(mint_ticket(ttl))
        return 0
    if cmd == "rotate":
        rotate_secret()
        print("secret rotated; all earlier tickets are revoked")
        return 0
    if cmd == "status":
        sel = SourceSelector()
        print(json.dumps({"selector": sel.state(), "route_plan": sel.route_plan()}, indent=1))
        return 0
    if cmd == "run":
        src = BrowserCaptureSource()
        src.start()
        print("browser ingest running:", src.status()["reason"], flush=True)
        try:
            while src.running:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        src.stop()
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
