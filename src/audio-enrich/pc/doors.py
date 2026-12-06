"""PC 'doors' server: one token-protected port, reached from the box through its own cloudflared quick tunnel.

Built 2026-11-24 (about 11:49 PM MST), voice call 8d6121ae. Needs the `websockets` package (audio-features .venv).
  Measurement door (read-only HTTP):  GET /files, GET /file/<features-YYYYMMDD-HHMMSS.jsonl>?offset=N
  Audio door (WebSocket):             GET /audio  -> hello JSON, then one binary message per 20 ms Opus packet
Every request needs "Authorization: Bearer <features token>" (its own token, not the audio pipe's). Nothing else is
served: no directory listing, no other file, nothing writable. Bound to 127.0.0.1 only.
Raw mode (2026-11-25 ~12:35 AM MST, Drayden's 12:31 AM override on call cab8967e): outbox=None turns the
measurement door off; the audio door then carries uncompressed 16 kHz mono int16 PCM (hello codec "pcm_s16le").
While the 'Guest's here' flag is on, the audio door sends no audio at all (one "paused" control message), and the
measurement door keeps serving the ambient lines.
"""
import asyncio
import hmac
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import af_common
import audio_stream as AS

MAX_BYTES = 1 << 20
NAME = re.compile(af_common.NAME_RE)


class Hub:
    """Fan-out of Opus packets to connected audio clients. Thread-safe publish from the capture thread."""

    def __init__(self, max_queue=150):   # 150 packets = 3 s; a slow client loses its oldest packets, never blocks
        self.loop = None
        self.clients = set()
        self.max_queue = max_queue
        self.seq = 0
        self.t0 = time.time()
        self.paused = False
        self.sent_bytes = 0
        self.sent_packets = 0
        self.hello_obj = None   # raw mode sets {"codec": "pcm_s16le", ...}; default is the Opus hello

    def hello_msg(self):
        if self.hello_obj is None:
            return AS.hello(self.t0)
        return json.dumps(dict(self.hello_obj, type="hello", t0=self.t0))

    def publish(self, cap_t, payload):
        if self.paused or self.loop is None:
            return
        msg = AS.pack(self.seq, (cap_t - self.t0) * 1000.0, payload)
        self.seq += 1
        self.loop.call_soon_threadsafe(self._fan, msg)

    def control(self, obj):
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self._fan, json.dumps(obj))

    def set_paused(self, paused):
        if paused != self.paused:
            self.paused = paused
            self.control({"type": "paused", "guest_here": True} if paused else {"type": "resumed"})

    def _fan(self, msg):
        for q in list(self.clients):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(msg)


def make_server_coro(outbox, token, hub, host="127.0.0.1", port=8768, log=lambda m: None):
    from websockets.asyncio.server import serve
    from websockets.datastructures import Headers
    from websockets.http11 import Response

    want = ("Bearer " + token).encode()
    outbox = Path(outbox).resolve() if outbox is not None else None   # None = raw mode: no measurement door

    def respond(code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode()
        return Response(code, {200: "OK", 401: "Unauthorized", 404: "Not Found", 400: "Bad Request"}.get(code, "Error"),
                        Headers([("Content-Type", ctype), ("Content-Length", str(len(b))), ("Cache-Control", "no-store")]), b)

    def process_request(connection, request):
        if not hmac.compare_digest((request.headers.get("Authorization") or "").encode(), want):
            log("rejected a request without the right token")
            return respond(401, '{"error":"unauthorized"}')
        u = urlparse(request.path)
        if u.path == "/audio":
            return None                      # continue the WebSocket handshake
        if outbox is None:
            return respond(404, '{"error":"not found"}')
        if u.path == "/files":
            files = [{"name": p.name, "size": p.stat().st_size} for p in sorted(outbox.glob("features-*.jsonl")) if NAME.match(p.name)]
            return respond(200, json.dumps({"files": files, "t": time.time()}))
        if u.path.startswith("/file/"):
            name = u.path[len("/file/"):]
            p = (outbox / name).resolve() if NAME.match(name) else None
            if p is None or p.parent != outbox or not p.is_file():
                return respond(404, '{"error":"not found"}')
            try:
                off = max(0, int((parse_qs(u.query).get("offset") or ["0"])[0]))
            except ValueError:
                return respond(400, '{"error":"bad offset"}')
            with open(p, "rb") as fh:
                fh.seek(off)
                data = fh.read(MAX_BYTES)
            end = data.rfind(b"\n")
            return respond(200, data[:end + 1] if end >= 0 else b"", "application/x-ndjson")
        return respond(404, '{"error":"not found"}')

    async def handler(ws):
        if urlparse(ws.request.path).path != "/audio":
            await ws.close(1008, "no")
            return
        q = asyncio.Queue(maxsize=hub.max_queue)
        hub.clients.add(q)
        log(f"audio client connected ({len(hub.clients)})")

        async def clock_echo():
            # Clock sync (2026-11-25 ~12:42 AM MST): the box sends {"type":"tping","b":box_time}; we answer at once
            # with our own clock so the box can estimate the PC-box offset NTP-style. Nothing else is accepted.
            async for m in ws:
                if isinstance(m, str) and len(m) < 200:
                    try:
                        o = json.loads(m)
                    except ValueError:
                        continue
                    if o.get("type") == "tping":
                        q_put = json.dumps({"type": "tpong", "b": o.get("b"), "p": time.time()})
                        await ws.send(q_put)
        echo = asyncio.create_task(clock_echo())
        try:
            await ws.send(hub.hello_msg())
            if hub.paused:
                await ws.send(json.dumps({"type": "paused", "guest_here": True}))
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=5.0)
                except asyncio.TimeoutError:
                    msg = json.dumps({"type": "ping", "t": time.time()})
                await ws.send(msg)
                if isinstance(msg, bytes):
                    hub.sent_bytes += len(msg)
                    hub.sent_packets += 1
        except Exception:
            pass
        finally:
            echo.cancel()
            hub.clients.discard(q)
            log(f"audio client gone ({len(hub.clients)})")

    async def main(stop_evt):
        hub.loop = asyncio.get_running_loop()
        async with serve(handler, host, port, process_request=process_request, max_size=2 ** 16, compression=None,
                         ping_interval=20, ping_timeout=60) as srv:  # 2026-11-27 4:54 PM: 60 s keepalive (was default 20 s)
            hub.server = srv
            while not stop_evt.is_set():
                await asyncio.sleep(0.2)

    return main


def run_in_thread(outbox, token, hub, port=8768, log=lambda m: None):
    """Start the doors server on a background thread. Returns (thread, stop_event)."""
    stop = threading.Event()
    main = make_server_coro(outbox, token, hub, port=port, log=log)
    th = threading.Thread(target=lambda: asyncio.run(main(stop)), name="doors", daemon=True)
    th.start()
    for _ in range(100):
        if hub.loop is not None and getattr(hub, "server", None) is not None:
            break
        time.sleep(0.02)
    return th, stop
