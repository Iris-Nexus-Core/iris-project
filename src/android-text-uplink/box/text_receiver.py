#!/usr/bin/env python3
"""Text-uplink receiver (box). TEXT ONLY: no audio, no microphone, no speech recognition.

Sits beside /workspace/audio-pipe/receiver/receiver.py and never replaces or imports it.
Accepts text lines from an upstream (the PC relay, or a phone/mock sender directly) and
writes them in the same lines.jsonl shape family the audio pipe uses.

Modes (same convention as receiver.py):
  server   listen on 127.0.0.1:<port> (default 8779); Bearer token checked on the upgrade.
  --connect ws(s)://.../down   dial OUT to the PC relay (the box has no inbound address).
  --connect-file FILE          re-read the URL from FILE on every retry.
  --exit-when-done             exit after the upstream says bye, or after --give-up-s offline.

Protocol (JSON text messages only; binary messages are refused and counted):
  upstream -> box : hello{session}, text{...see textlink_common...}, pong{t0,t1}, bye
  box -> upstream : welcome{session, last_seq:{Phone:n}}, ack{seq}, ping{t0}
Dedupe: seq <= last_seq for the session is dropped (last_seq survives restarts by
reading out/<session>/lines.jsonl).
Outputs (never touches any memory files): out/<session>/lines.jsonl, out/<session>/frames.log.
Token: box/token (mode 600), never printed or logged.
Off switch: touch box/RECEIVER_OFF (checked every second), or kill the PID in box/text_receiver.pid.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "vendor"))          # copy of websockets 17.4 (from audio-pipe vendor)
sys.path.insert(0, str(ROOT / "pc-staged"))
import textlink_common as tl  # noqa: E402
import websockets  # noqa: E402
from websockets.asyncio.server import serve  # noqa: E402
from websockets.http11 import Response  # noqa: E402
from websockets.datastructures import Headers  # noqa: E402

log = tl.log


class Session:
    def __init__(self, out: Path, sid: str):
        self.sid = sid
        self.dir = out / sid
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lines_path = self.dir / "lines.jsonl"
        self.last_seq = -1
        if self.lines_path.exists():
            for raw in self.lines_path.read_text(encoding="utf-8").splitlines():
                try:
                    self.last_seq = max(self.last_seq, int(json.loads(raw)["seq"]))
                except Exception:
                    pass
        self.dups = 0
        self.rejected = 0
        self.written = 0
        self.f_lines = open(self.lines_path, "a", encoding="utf-8")
        self.f_ev = open(self.dir / "frames.log", "a", encoding="utf-8")

    def event(self, msg: str):
        self.f_ev.write(f"{tl.iso(tl.now_ms())}  {msg}\n")
        self.f_ev.flush()


class Store:
    def __init__(self, out: Path):
        self.out = out
        self.sessions: dict[str, Session] = {}

    def session(self, sid: str) -> Session:
        s = self.sessions.get(sid)
        if s is None:
            s = self.sessions[sid] = Session(self.out, sid)
        return s


STATE = {"bye": False}


def make_handler(store: Store, via_default: str):
    async def handler(ws):
        req = getattr(ws, "request", None)
        peer = (req.headers.get("CF-Connecting-IP") if req is not None and req.headers.get("CF-Connecting-IP") else None) or str(ws.remote_address)
        sess = None
        clock = {"off": None, "rtt": None}

        async def pinger():
            while True:
                await ws.send(tl.dumps({"type": "ping", "t0": tl.now_ms()}))
                await asyncio.sleep(tl.PING_S)

        ptask = asyncio.create_task(pinger())
        try:
            async for msg in ws:
                recv = tl.now_ms()
                if isinstance(msg, (bytes, bytearray)):
                    if sess:
                        sess.rejected += 1
                        sess.event("refused a binary message (text-only link)")
                    continue
                try:
                    m = json.loads(msg)
                except Exception:
                    continue
                t = m.get("type")
                if t == "hello":
                    sid = str(m.get("session", ""))
                    if not tl.SID_RE.match(sid):
                        await ws.close(1008, "bad hello")
                        return
                    sess = store.session(sid)
                    sess.event(f"hello from {peer} sender={m.get('sender')} device={m.get('device')}")
                    log(f"session {sid} hello from {peer}; resume after seq {sess.last_seq}")
                    await ws.send(tl.dumps({"type": "welcome", "session": sid, "last_seq": {"Phone": sess.last_seq}}))
                elif t == "text":
                    if sess is None or str(m.get("session", sess.sid)) != sess.sid:
                        continue
                    why = tl.validate_text(m)
                    if why:
                        sess.rejected += 1
                        sess.event(f"rejected frame seq={m.get('seq')}: {why}")
                        continue
                    seq = m["seq"]
                    if seq <= sess.last_seq:
                        sess.dups += 1
                        await ws.send(tl.dumps({"type": "ack", "seq": sess.last_seq}))
                        continue
                    if sess.last_seq >= 0 and seq > sess.last_seq + 1:
                        sess.event(f"gap seq {sess.last_seq}->{seq} (lines lost upstream)")
                    via = "relay" if "relay_recv_ms" in m else via_default
                    up_off = clock["off"]
                    ph_off = m.get("phone_offset_ms") if via == "relay" else None
                    sent_box = float(m["sent_ms"]) - (ph_off or 0.0) - (up_off or 0.0)
                    line = {
                        "track": m["track"],
                        "text": m["text"],
                        "kind": m.get("kind", "typed"),
                        "session": sess.sid,
                        "seq": seq,
                        "capture_start": tl.iso(sent_box),
                        "capture_end": tl.iso(sent_box),
                        "sent_at": tl.iso(m["sent_ms"]),
                        "relay_received_at": tl.iso(m.get("relay_recv_ms")),
                        "received_at": tl.iso(recv),
                        "final_at": tl.iso(recv),
                        "sent_to_received_ms": round(recv - sent_box),
                        "clock_offset_ms": None if up_off is None else round(up_off, 1),
                        "phone_clock_offset_ms": None if ph_off is None else round(float(ph_off), 1),
                        "via": via,
                        "source": "text-uplink",
                    }
                    sess.f_lines.write(json.dumps(line, ensure_ascii=False) + "\n")
                    sess.f_lines.flush()
                    sess.last_seq = seq
                    sess.written += 1
                    await ws.send(tl.dumps({"type": "ack", "seq": seq}))
                elif t == "pong":
                    try:
                        t0 = float(m["t0"]); t1 = float(m["t1"]); t2 = tl.now_ms()
                    except Exception:
                        continue
                    rtt = t2 - t0
                    if clock["rtt"] is None or rtt <= clock["rtt"] * 1.5 or rtt < 400:
                        clock["off"] = t1 - (t0 + t2) / 2.0
                        clock["rtt"] = round(rtt, 1)
                elif t == "ping":
                    await ws.send(tl.dumps({"type": "pong", "t0": m.get("t0"), "t1": tl.now_ms()}))
                elif t == "bye":
                    if sess:
                        sess.event("upstream said bye")
                    STATE["bye"] = True
                    break
        except websockets.ConnectionClosed:
            pass
        except Exception as e:
            log(f"handler error: {type(e).__name__}: {str(e)[:120]}")
        finally:
            ptask.cancel()
            if sess:
                sess.event(f"disconnect; last_seq={sess.last_seq} written={sess.written} dups={sess.dups} "
                           f"rejected={sess.rejected} offset={clock['off']} rtt={clock['rtt']}")
                log(f"session {sess.sid} disconnected (written={sess.written} dups={sess.dups})")
    return handler


async def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--connect", help="client mode: ws(s):// URL of the PC relay's /down path")
    ap.add_argument("--connect-file")
    ap.add_argument("--exit-when-done", action="store_true")
    ap.add_argument("--give-up-s", type=float, default=120.0)
    ap.add_argument("--port", type=int, default=int(os.environ.get("TEXTLINK_PORT", "8779")))
    ap.add_argument("--token-file", default=str(HERE / "token"))
    ap.add_argument("--out", default=str(ROOT / "out"))
    ap.add_argument("--pid-file", default=str(HERE / "text_receiver.pid"))
    args = ap.parse_args(argv)
    token = tl.load_token(args.token_file)
    store = Store(Path(args.out))
    off = HERE / "RECEIVER_OFF"
    Path(args.pid_file).write_text(str(os.getpid()))

    async def watch_off():
        while not off.exists():
            await asyncio.sleep(1)
        log("RECEIVER_OFF found; exiting")
        os._exit(0)

    asyncio.create_task(watch_off())

    if args.connect or args.connect_file:
        from websockets.asyncio.client import connect
        handler = make_handler(store, "relay")
        backoff, last_ok = 0.5, time.time()
        while True:
            if args.exit_when_done and STATE["bye"]:
                log("upstream said bye; exiting (watcher mode)")
                return
            if args.exit_when_done and time.time() - last_ok > args.give_up_s:
                log(f"no connection for {args.give_up_s:.0f}s; exiting (watcher mode)")
                return
            url = args.connect
            if args.connect_file:
                try:
                    url = Path(args.connect_file).read_text().strip()
                except OSError:
                    url = None
            if not url:
                await asyncio.sleep(2)
                continue
            try:
                async with connect(url, additional_headers={"Authorization": "Bearer " + token},
                                   open_timeout=15, ping_interval=20, ping_timeout=20, max_size=2**20) as ws:
                    log(f"connected out to relay at {url.split('//')[-1].split('/')[0]}")
                    backoff = 0.5
                    await handler(ws)
                    last_ok = time.time()
            except Exception as e:
                log(f"connect failed/lost: {type(e).__name__}; retry in {backoff:.1f}s")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 8.0)

    def process_request(conn, request):
        if not tl.auth_ok(request.headers.get("Authorization", ""), token):
            log(f"rejected upgrade from {request.headers.get('CF-Connecting-IP', '?')} (bad/missing token)")
            return Response(401, "Unauthorized", Headers(), b"unauthorized\n")
        return None

    async with serve(make_handler(store, "direct"), "127.0.0.1", args.port, process_request=process_request,
                     max_size=2**20, ping_interval=20, ping_timeout=20):
        log(f"listening on ws://127.0.0.1:{args.port} (text only)")
        await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
