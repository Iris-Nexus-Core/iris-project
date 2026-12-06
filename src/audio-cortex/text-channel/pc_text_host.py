#!/usr/bin/env python3
"""PC text host: the dedicated text-only channel's listener (protocol in text_channel.py). Runs as its OWN process on
its OWN port (default 127.0.0.1:8792), so the live audio host (pc_host.py on 8790/8791), IrisCapture and the audio
tunnels are never restarted, edited or touched. Built 2026-12-03 ~6:05 PM MST (Drayden's OK, open call ~5:58 PM).

  python pc_text_host.py run [--port 8792] [--tunnel-log FILE]   foreground; publishes the sealed /text address only
                                                                  when --tunnel-log is given (own topic label "text")
  python pc_text_host.py status | stop

Holds the last 2000 records in memory only (no audio ever; text + word times only). The up-token for /up is created
on first run in secrets/text_up_token.txt; /up accepts loopback connections only. /text needs a text ticket minted
from the shared features token (cortex-text key label, not the audio pull key). Binary messages are refused.
"""
from __future__ import annotations

import asyncio
import collections
import json
import os
import secrets
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import text_channel as TC  # noqa: E402

DIR = Path(os.environ.get("IRIS_TEXT_HOST_DIR") or HERE)
TOKEN_CANDIDATES = [os.environ.get("IRIS_FEATURES_TOKEN"), str(HERE.parent.parent / "audio-features" / "features_token.txt"),
                    str(HERE.parent / "audio-features" / "features_token.txt")]


def _log(msg):
    (DIR / "logs").mkdir(parents=True, exist_ok=True)
    with (DIR / "logs" / "text_host.log").open("a", encoding="utf-8") as fh:
        fh.write(time.strftime("%Y-%m-%d %I:%M:%S %p ") + msg + "\n")


def features_token():
    for p in TOKEN_CANDIDATES:
        if p and Path(p).exists():
            return Path(p).read_text().strip()
    return None


def up_token(create=True):
    p = DIR / "secrets" / "text_up_token.txt"
    if not p.exists() and create:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_hex(32))
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    return p.read_text().strip() if p.exists() else None


class TextHost:
    def __init__(self, port=TC.DEFAULT_PORT, token=None, up=None, keep=2000):
        self.port = TC.check_port(port)
        self.token = token if token is not None else features_token()
        self.up = up if up is not None else up_token()
        self.buf = collections.deque(maxlen=keep)
        self.seq = 0
        self.box = None
        self.new = asyncio.Event()
        self.stats = {"up_conns": 0, "box_conns": 0, "records": 0, "refused": 0, "binary_refused": 0, "sent": 0}

    async def handler(self, ws):
        path = ws.request.path if getattr(ws, "request", None) else "/"
        try:
            first = await asyncio.wait_for(ws.recv(), 5)
        except Exception:
            return await ws.close(TC.CLOSE["auth"], "auth required")
        if not isinstance(first, str):
            self.stats["binary_refused"] += 1
            return await ws.close(TC.CLOSE["binary"], "binary refused")
        try:
            m = json.loads(first)
        except ValueError:
            m = {}
        if path == "/up":
            peer = (ws.remote_address or ("?",))[0]
            if peer not in ("127.0.0.1", "::1") or m.get("type") != "auth" or m.get("role") != "up" \
                    or not self.up or not secrets.compare_digest(str(m.get("token") or ""), self.up):
                self.stats["refused"] += 1
                return await ws.close(TC.CLOSE["unauthorized"], "unauthorized")
            return await self._up(ws)
        if path == "/text":
            if m.get("type") != "auth" or m.get("role") != "text" or not self.token \
                    or not TC.verify_ticket(self.token, m.get("ticket")):
                self.stats["refused"] += 1
                await asyncio.sleep(0.5)
                return await ws.close(TC.CLOSE["unauthorized"], "unauthorized")
            return await self._box(ws)
        return await ws.close(TC.CLOSE["unauthorized"], "unknown route")

    async def _up(self, ws):
        self.stats["up_conns"] += 1
        await ws.send(json.dumps({"type": "ready", "role": "up", "v": TC.V}))
        async for raw in ws:
            if not isinstance(raw, str):
                self.stats["binary_refused"] += 1
                return await ws.close(TC.CLOSE["binary"], "binary refused")
            try:
                rec = TC.validate_words(json.loads(raw))
            except ValueError:
                rec = None
            if rec is None:
                continue
            self.seq += 1
            out = dict(rec, seq=self.seq, sender_seq=rec["seq"], host_unix_s=time.time())
            self.buf.append(out)
            self.stats["records"] += 1
            self.new.set()
            await ws.send(json.dumps({"type": "ack", "seq": rec["seq"]}))

    async def _box(self, ws):
        if self.box is not None:
            try:
                await self.box.close(TC.CLOSE["replaced"], "replaced")
            except Exception:
                pass
        self.box = ws
        self.stats["box_conns"] += 1
        await ws.send(json.dumps({"type": "ready", "role": "text", "v": TC.V, "last_seq": self.seq}))
        after = 0
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 5))
            after = int(hello.get("after_seq") or 0) if hello.get("type") == "hello" else 0
        except Exception:
            pass
        sent = after
        try:
            while self.box is ws:
                pending = [r for r in list(self.buf) if r["seq"] > sent]
                for r in pending:
                    await ws.send(json.dumps(r))
                    sent = r["seq"]
                    self.stats["sent"] += 1
                self.new.clear()
                try:
                    await asyncio.wait_for(self.new.wait(), 1.0)
                except asyncio.TimeoutError:
                    await ws.ping()
        except Exception:
            pass                                  # box went away; it resends hello(after_seq) on reconnect
        finally:
            if self.box is ws:
                self.box = None

    async def serve(self, stop_file=None, tunnel_log=None):
        from websockets.asyncio.server import serve
        async with serve(self.handler, "127.0.0.1", self.port, max_size=1 << 16, compression=None):
            _log(f"text host up on 127.0.0.1:{self.port}")
            last_pub, last_url = 0.0, None
            while not (stop_file and Path(stop_file).exists()):
                await asyncio.sleep(1)
                self._status()
                if tunnel_log and self.token:
                    url = _tunnel_url(tunnel_log)
                    if url and (url != last_url or time.time() - last_pub > 1200):
                        try:
                            await asyncio.get_running_loop().run_in_executor(None, TC.publish_address, self.token, url)
                            last_pub, last_url = time.time(), url
                        except Exception as e:
                            _log(f"publish failed: {type(e).__name__}")
                            last_pub = time.time()      # back off 20 min; never hammer ntfy (shared daily cap)

    def _status(self):
        (DIR / "state").mkdir(parents=True, exist_ok=True)
        st = dict(self.stats, port=self.port, seq=self.seq, box_connected=self.box is not None, t=time.time())
        tmp = DIR / "state" / "text_host_status.tmp"
        tmp.write_text(json.dumps(st))
        os.replace(tmp, DIR / "state" / "text_host_status.json")


def _tunnel_url(path):
    import re
    try:
        m = re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com", Path(path).read_text(errors="ignore"))
        return m[-1] if m else None
    except OSError:
        return None


def main(argv):
    cmd = argv[0] if argv else "status"
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else TC.DEFAULT_PORT
    tlog = argv[argv.index("--tunnel-log") + 1] if "--tunnel-log" in argv else None
    stop = DIR / "state" / "TEXT_HOST_STOP"
    if cmd == "run":
        if stop.exists():
            stop.unlink()
        (DIR / "state").mkdir(parents=True, exist_ok=True)
        (DIR / "state" / "text_host.pid").write_text(str(os.getpid()))
        asyncio.run(TextHost(port).serve(stop_file=stop, tunnel_log=tlog))
        return 0
    if cmd == "stop":
        stop.parent.mkdir(parents=True, exist_ok=True)
        stop.write_text("stop")
        print("TEXT_HOST_STOP written; the text host exits within a second (audio host untouched)")
        return 0
    if cmd == "status":
        p = DIR / "state" / "text_host_status.json"
        print(p.read_text() if p.exists() else "no status (text host not running)")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
