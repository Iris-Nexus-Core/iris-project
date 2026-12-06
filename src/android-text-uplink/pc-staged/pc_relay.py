#!/usr/bin/env python3
"""Text-uplink relay (meant for Drayden's Windows PC; STAGED, not installed). TEXT ONLY.

Why a relay: the box has no inbound address, and a phone usually can't host one either.
The PC hosts one loopback WebSocket server, exposed through a cloudflared tunnel, with two paths:
  /up    the phone (or the mock sender) connects here with the PHONE token
  /down  the box's text_receiver.py dials out to here with the BOX token
The relay keeps the last BUFFER_LINES lines per phone session in memory and forwards them
to the box with the same hello/welcome/resend scheme as the audio pipe, so lines typed
while the box is offline are delivered when it connects.

Per hop: hello{session} -> welcome{last_seq} -> text frames after last_seq; ack{seq};
ping{t0} / pong{t0,t1} every 5 s; bye. Duplicates (seq <= last) are dropped at every hop.
This file never opens a microphone, never handles audio, and does not touch the audio pipe,
capture_call.py or any running process. Stop: create STOP in this folder, or Ctrl+C.
Tokens (token.txt = box, token_phone.txt = phone) are never printed or logged.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

APP = Path(__file__).resolve().parent
for p in (APP, APP.parent / "vendor"):           # vendor/ exists only on the box copy
    if p.exists():
        sys.path.insert(0, str(p))
import textlink_common as tl  # noqa: E402
import websockets  # noqa: E402
from websockets.asyncio.server import serve  # noqa: E402
from websockets.http11 import Response  # noqa: E402
from websockets.datastructures import Headers  # noqa: E402

BUFFER_LINES = 2000
DEFAULT_CONFIG = {
    "port": 8778,
    "auto_stop_minutes": 0,              # 0 = run until stopped (the PC must stay on for the phone)
    "publish_url_via_ntfy": False,       # sealed ntfy.sh hand-off (approved 2026-11-19 for this link only)
    "phone_republish_hours": 6,          # re-announce the phone start this often (ntfy.sh caches 12 h)
    "cloudflared_path": r"C:\Users\<PC_USER>\GrokBot-CallCapture\audio-pipe\cloudflared.exe",
    "tunnel_mode": "quick",              # "quick" (no account, URL changes each run) or "named"
    "named_tunnel_url": "",              # e.g. wss://text.example.com, if a named tunnel is approved
}


def log(msg):
    tl.log(msg)


def load_config(path: Path) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update({k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if not k.startswith("_")})
    except FileNotFoundError:
        pass
    return cfg


class Buffer:
    def __init__(self):
        self.sessions: "collections.OrderedDict[str, dict]" = collections.OrderedDict()
        self.wake = asyncio.Event()

    def get(self, sid):
        s = self.sessions.get(sid)
        if s is None:
            s = self.sessions[sid] = {"frames": collections.deque(maxlen=BUFFER_LINES), "last_seq": -1, "dups": 0}
        return s


class Relay:
    def __init__(self, box_token: str, phone_token: str, port: int, stop_path: Path | None = None):
        self.box_token, self.phone_token, self.port = box_token, phone_token, port
        self.buf = Buffer()
        self.box_ws = None
        self.stop_path = stop_path
        self.stats = {"phone_frames": 0, "phone_dups": 0, "forwarded": 0, "rejected_upgrades": 0}

    def process_request(self, conn, request):
        path = request.path.split("?")[0]
        want = {"/up": self.phone_token, "/down": self.box_token}.get(path)
        if want is None:
            return Response(404, "Not Found", Headers(), b"not found\n")
        if not tl.auth_ok(request.headers.get("Authorization", ""), want):
            self.stats["rejected_upgrades"] += 1
            log(f"rejected {path} upgrade (bad/missing token)")
            return Response(401, "Unauthorized", Headers(), b"unauthorized\n")
        return None

    async def handler(self, ws):
        path = ws.request.path.split("?")[0]
        if path == "/up":
            await self.phone(ws)
        else:
            await self.box(ws)

    # ---------- phone side (/up): store, ack, ping ----------
    async def phone(self, ws):
        sess = None
        clock = {"off": None, "rtt": None}

        async def pinger():
            while True:
                await ws.send(tl.dumps({"type": "ping", "t0": tl.now_ms()}))
                await asyncio.sleep(tl.PING_S)

        ptask = asyncio.create_task(pinger())
        sid = None
        try:
            async for msg in ws:
                if isinstance(msg, (bytes, bytearray)):
                    continue                                  # text only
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
                    sess = self.buf.get(sid)
                    log(f"phone session {sid} connected (device={m.get('device')}); resume after seq {sess['last_seq']}")
                    await ws.send(tl.dumps({"type": "welcome", "session": sid, "last_seq": {"Phone": sess["last_seq"]}}))
                elif t == "text" and sess is not None:
                    if tl.validate_text(m) or str(m.get("session", sid)) != sid:
                        continue
                    if m["seq"] <= sess["last_seq"]:
                        sess["dups"] += 1
                        self.stats["phone_dups"] += 1
                    else:
                        f = {k: m[k] for k in ("type", "v", "track", "seq", "sent_ms", "text", "kind") if k in m}
                        f["session"] = sid
                        f["relay_recv_ms"] = tl.now_ms()
                        f["phone_offset_ms"] = clock["off"]
                        sess["frames"].append(f)
                        sess["last_seq"] = m["seq"]
                        self.stats["phone_frames"] += 1
                        self.buf.wake.set()
                    await ws.send(tl.dumps({"type": "ack", "seq": sess["last_seq"]}))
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
                    log(f"phone session {sid} said bye")
                    break
        except websockets.ConnectionClosed:
            pass
        finally:
            ptask.cancel()
            if sid:
                log(f"phone session {sid} disconnected (stored up to seq {self.buf.get(sid)['last_seq']})")

    # ---------- box side (/down): act as the upstream sender ----------
    async def box(self, ws):
        if self.box_ws is not None:
            try:
                await self.box_ws.close(1000, "replaced")
            except Exception:
                pass
        self.box_ws = ws
        log("box receiver connected")
        welcomes: asyncio.Queue = asyncio.Queue()

        async def reader():
            async for m in ws:
                if isinstance(m, str):
                    j = json.loads(m)
                    if j.get("type") == "ping":
                        await ws.send(tl.dumps({"type": "pong", "t0": j.get("t0"), "t1": tl.now_ms()}))
                    elif j.get("type") == "welcome":
                        await welcomes.put(j)

        rtask = asyncio.create_task(reader())
        box_last: dict[str, int] = {}
        current = None
        try:
            while True:
                self.buf.wake.clear()
                for sid, s in list(self.buf.sessions.items()):
                    if s["last_seq"] <= box_last.get(sid, -2) or not s["frames"]:
                        continue
                    if current != sid:
                        await ws.send(tl.dumps({"type": "hello", "session": sid, "sender": "pc_relay.py",
                                                "device": "relay", "tracks": ["Phone"]}))
                        w = await asyncio.wait_for(welcomes.get(), 10)
                        box_last[sid] = int(w.get("last_seq", {}).get("Phone", -1))
                        current = sid
                    for f in list(s["frames"]):
                        if f["seq"] > box_last[sid]:
                            await ws.send(tl.dumps(f))
                            box_last[sid] = f["seq"]
                            self.stats["forwarded"] += 1
                if rtask.done():
                    rtask.result()
                    return
                try:
                    await asyncio.wait_for(self.buf.wake.wait(), 0.25)
                except asyncio.TimeoutError:
                    pass
        except websockets.ConnectionClosed:
            pass
        finally:
            rtask.cancel()
            if self.box_ws is ws:
                self.box_ws = None
            log("box receiver disconnected; buffering")

    async def run(self, stop_after_s: float = 0):
        async with serve(self.handler, "127.0.0.1", self.port, process_request=self.process_request,
                         max_size=2**20, ping_interval=20, ping_timeout=20):
            log(f"relay serving on 127.0.0.1:{self.port} (/up phone, /down box; text only)")
            t_end = time.time() + stop_after_s if stop_after_s > 0 else None
            while True:
                if self.stop_path is not None and self.stop_path.exists():
                    log("STOP file found; stopping")
                    break
                if t_end and time.time() > t_end:
                    log("auto-stop time reached")
                    break
                await asyncio.sleep(1)
            if self.box_ws is not None:
                try:
                    await self.box_ws.send(tl.dumps({"type": "bye"}))
                except Exception:
                    pass
        log(f"stats {json.dumps(self.stats)}")


# ---------- sealed ntfy hand-off (approved by Drayden, call 6bf3be16, 2026-11-19 ~4:08 PM MST) ----------
# Two separate sealed announcements, each sealed with keys derived from ITS OWN token and posted to the
# topic derived from that token: the box gets <url>/down, the phone gets <url>/up. Nothing in plaintext:
# no URL, no token, no session name is ever visible to ntfy.sh. Logs never show tokens or the full URL.
def _pub(token, obj, who):
    for attempt in range(3):
        try:
            if tl.publish(token, obj):
                log(f"sealed {obj['type']} announced to the {who} topic")
                return True
        except Exception as e:
            log(f"{who} {obj['type']} announcement failed ({type(e).__name__}); attempt {attempt + 1}/3")
        time.sleep(2 * (attempt + 1))
    return False


def announce_start(box_token, phone_token, url, session):
    base = url.rstrip("/")
    ok_box = _pub(box_token, {"type": "start", "url": base + "/down", "session": session}, "box")
    ok_phone = _pub(phone_token, {"type": "start", "url": base + "/up", "session": session}, "phone")
    return ok_box, ok_phone


def announce_stop(box_token, phone_token, session):
    _pub(box_token, {"type": "stop", "session": session}, "box")
    _pub(phone_token, {"type": "stop", "session": session}, "phone")


def announcer(box_token, phone_token, url, session, republish_hours, stop_path):
    """Announce once at start, then re-announce to the PHONE topic every republish_hours so a phone
    that looks hours later still finds a fresh copy in the ntfy.sh 12-hour cache."""
    announce_start(box_token, phone_token, url, session)
    if republish_hours <= 0:
        return
    next_t = time.time() + republish_hours * 3600
    while not stop_path.exists():
        time.sleep(5)
        if time.time() >= next_t:
            _pub(phone_token, {"type": "start", "url": url.rstrip("/") + "/up", "session": session}, "phone")
            next_t = time.time() + republish_hours * 3600


def start_quick_tunnel(exe: str, port: int, folder: Path):
    if not Path(exe).exists():
        raise SystemExit("cloudflared not found at cloudflared_path (see text_relay_config.json)")
    lf = open(folder / "cloudflared_text.log", "w", encoding="utf-8")
    p = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
                         stdout=lf, stderr=subprocess.STDOUT,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    url = None
    for _ in range(60):
        time.sleep(0.5)
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", (folder / "cloudflared_text.log").read_text(errors="ignore"))
        if m:
            url = m.group(0).replace("https://", "wss://")
            break
    if url:
        (folder / "text_tunnel_url.txt").write_text(url + "\n")
        log(f"tunnel up: {url.split('//')[1][:6]}… (full URL in text_tunnel_url.txt)")
    else:
        log("tunnel URL not seen yet; see cloudflared_text.log")
    return p, url


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int)
    ap.add_argument("--tunnel", action="store_true", help="start the cloudflared tunnel (PC only)")
    ap.add_argument("--max-minutes", type=float)
    ap.add_argument("--token-file", default=str(APP / "token.txt"))
    ap.add_argument("--phone-token-file", default=str(APP / "token_phone.txt"))
    ap.add_argument("--config", default=str(APP / "text_relay_config.json"))
    ap.add_argument("--log-file", help="append the status log here (needed under pythonw, which has no console)")
    ap.add_argument("--announce-url", help="TESTS ONLY: announce this ws://127.0.0.1:<port> base URL without a tunnel")
    ap.add_argument("--run-dir", default=str(APP), help="where relay.pid and STOP live (default: this folder)")
    args = ap.parse_args(argv)
    run_dir = Path(args.run_dir)
    if args.log_file or sys.stdout is None:
        sys.stdout = sys.stderr = open(args.log_file or (APP / "relay_status.log"), "a", encoding="utf-8", buffering=1)
    run_dir.mkdir(parents=True, exist_ok=True)

    def _term(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _term)
    cfg = load_config(Path(args.config))
    port = args.port or int(cfg["port"])
    minutes = float(cfg["auto_stop_minutes"] if args.max_minutes is None else args.max_minutes)
    stop = run_dir / "STOP"
    stop.unlink(missing_ok=True)
    (run_dir / "relay.pid").write_text(str(os.getpid()))
    box_token = tl.load_token(args.token_file)
    phone_token = tl.load_token(args.phone_token_file)
    tunnel, url, session = None, None, datetime.now(tl.TZ).strftime("relay-%Y%m%d-%H%M%S")
    if args.announce_url and not args.tunnel:
        if not args.announce_url.startswith("ws://127.0.0.1:"):
            raise SystemExit("--announce-url is for local tests only (ws://127.0.0.1:<port>)")
        url = args.announce_url
        if cfg.get("publish_url_via_ntfy"):
            threading.Thread(target=announcer, args=(box_token, phone_token, url, session,
                                                     float(cfg.get("phone_republish_hours", 6)), stop),
                             daemon=True).start()
    if args.tunnel:
        if cfg["tunnel_mode"] == "named" and cfg.get("named_tunnel_url"):
            url = cfg["named_tunnel_url"]       # cloudflared service runs the named tunnel itself
        else:
            tunnel, url = start_quick_tunnel(cfg["cloudflared_path"], port, APP)
        if url and cfg.get("publish_url_via_ntfy"):
            threading.Thread(target=announcer, args=(box_token, phone_token, url, session,
                                                     float(cfg.get("phone_republish_hours", 6)), stop),
                             daemon=True).start()
    try:
        asyncio.run(Relay(box_token, phone_token, port, stop).run(minutes * 60))
    except KeyboardInterrupt:
        pass
    finally:
        if url and cfg.get("publish_url_via_ntfy"):
            announce_stop(box_token, phone_token, session)
        if tunnel:
            tunnel.terminate()
        (run_dir / "relay.pid").unlink(missing_ok=True)
        stop.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
