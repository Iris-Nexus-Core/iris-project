#!/usr/bin/env python3
"""Mock phone sender for the text uplink. TEXT ONLY (typed or scripted lines; no audio).

Stands in for the phone so the link can be tested with no real phone. Speaks the same
protocol a phone app will: hello -> welcome(last_seq) -> text frames after last_seq,
answers ping with pong, keeps a resend window of the last WINDOW lines (so a relay or
box restart loses nothing still in the window), says bye at the end.

Examples (box, localhost only):
  python3 mock_phone_sender.py --url ws://127.0.0.1:8778/up --text "hello" --text "second line"
  python3 mock_phone_sender.py --url ws://127.0.0.1:8778/up --lines script.txt --interval 0.2
  python3 mock_phone_sender.py --url ws://127.0.0.1:8778/up --stdin      (type lines, Ctrl+D ends)
Test knobs: --drop-after N closes the socket once after N frames (forces reconnect + resend);
--dup-every N sends every Nth frame twice. Prints a one-line JSON summary at the end.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "vendor"))
sys.path.insert(0, str(ROOT / "pc-staged"))
import textlink_common as tl  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

WINDOW = 500


class MockPhone:
    def __init__(self, args, token):
        self.args, self.token = args, token
        self.session = args.session or datetime.now(tl.TZ).strftime("mock-%Y%m%d-%H%M%S")
        self.frames: list[dict] = []
        self.next_seq = 0
        self.acked = -1
        self.done_producing = False
        self.new = asyncio.Event()
        self.stats = {"session": self.session, "produced": 0, "sent": 0, "resent": 0, "dup_sent": 0,
                      "reconnects": 0, "acked": -1, "rtt_ms": None, "pongs": 0}
        self.dropped_once = False

    def add(self, text: str, kind: str):
        f = {"type": "text", "v": 1, "session": self.session, "track": "Phone", "seq": self.next_seq,
             "sent_ms": tl.now_ms(), "text": text, "kind": kind}
        self.next_seq += 1
        self.frames.append(f)
        del self.frames[:-WINDOW]
        self.stats["produced"] += 1
        self.new.set()

    async def producer(self):
        a = self.args
        items = list(a.text or [])
        if a.lines:
            items += [l for l in Path(a.lines).read_text(encoding="utf-8").splitlines() if l.strip()]
        for t in items:
            self.add(t, a.kind)
            if a.interval:
                await asyncio.sleep(a.interval)
        if a.stdin:
            loop = asyncio.get_running_loop()
            while True:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    break
                if line.strip():
                    self.add(line.rstrip("\n"), "typed")
        self.done_producing = True
        self.new.set()

    async def pump(self, ws):
        await ws.send(tl.dumps({"type": "hello", "session": self.session, "sender": "mock_phone_sender.py",
                                "device": "mock", "tracks": ["Phone"]}))
        # the server may ping before it welcomes; answer pings until the welcome arrives
        t_end = time.time() + 10
        while True:
            w = json.loads(await asyncio.wait_for(ws.recv(), max(0.1, t_end - time.time())))
            if w.get("type") == "welcome":
                break
            if w.get("type") == "ping":
                await ws.send(tl.dumps({"type": "pong", "t0": w.get("t0"), "t1": tl.now_ms()}))
        last = int(w.get("last_seq", {}).get("Phone", -1))
        sent_before = {f["seq"] for f in self.frames if f.get("_sent")}

        async def reader():
            async for m in ws:
                j = json.loads(m)
                if j.get("type") == "ping":
                    await ws.send(tl.dumps({"type": "pong", "t0": j.get("t0"), "t1": tl.now_ms()}))
                elif j.get("type") == "ack":
                    self.acked = max(self.acked, int(j.get("seq", -1)))
                    self.new.set()
                elif j.get("type") == "pong":
                    self.stats["pongs"] += 1
                    self.stats["rtt_ms"] = round(tl.now_ms() - float(j.get("t0", 0)), 2)

        rtask = asyncio.create_task(reader())
        t_ping = tl.now_ms()
        await ws.send(tl.dumps({"type": "ping", "t0": t_ping}))
        try:
            n_this_conn = 0
            while True:
                self.new.clear()
                for f in list(self.frames):
                    if f["seq"] <= last:
                        continue
                    wire = {k: v for k, v in f.items() if not k.startswith("_")}
                    await ws.send(tl.dumps(wire))
                    if f["seq"] in sent_before:
                        self.stats["resent"] += 1
                    f["_sent"] = True
                    self.stats["sent"] += 1
                    last = f["seq"]
                    n_this_conn += 1
                    if self.args.dup_every and (f["seq"] + 1) % self.args.dup_every == 0:
                        await ws.send(tl.dumps(wire))
                        self.stats["dup_sent"] += 1
                    if self.args.drop_after and not self.dropped_once and self.stats["sent"] >= self.args.drop_after:
                        self.dropped_once = True
                        await ws.close(1001, "mock drop")
                        return False
                if self.done_producing and self.acked >= self.next_seq - 1:
                    await ws.send(tl.dumps({"type": "bye"}))
                    return True
                if rtask.done():
                    rtask.result()
                    return False
                try:
                    await asyncio.wait_for(self.new.wait(), 0.25)
                except asyncio.TimeoutError:
                    pass
        finally:
            rtask.cancel()

    async def run(self):
        prod = asyncio.create_task(self.producer())
        backoff = 0.2
        deadline = time.time() + self.args.timeout
        while time.time() < deadline:
            url = self.args.url or Path(self.args.url_file).read_text().strip()
            try:
                async with connect(url, additional_headers={"Authorization": "Bearer " + self.token},
                                   open_timeout=10, ping_interval=20, ping_timeout=20) as ws:
                    backoff = 0.2
                    if await self.pump(ws):
                        break
            except Exception as e:
                tl.log(f"mock sender: connection lost/failed ({type(e).__name__}); retry in {backoff:.1f}s")
            self.stats["reconnects"] += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 4.0)
        prod.cancel()
        self.stats["acked"] = self.acked
        return self.stats


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--url-file")
    ap.add_argument("--token-file", default=str(HERE / "token_phone.txt"))
    ap.add_argument("--session")
    ap.add_argument("--text", action="append")
    ap.add_argument("--lines")
    ap.add_argument("--stdin", action="store_true")
    ap.add_argument("--kind", default="scripted", choices=["typed", "scripted"])
    ap.add_argument("--interval", type=float, default=0.0)
    ap.add_argument("--drop-after", type=int, default=0)
    ap.add_argument("--dup-every", type=int, default=0)
    ap.add_argument("--timeout", type=float, default=60.0)
    args = ap.parse_args(argv)
    if not (args.url or args.url_file):
        ap.error("--url or --url-file is required")
    stats = asyncio.run(MockPhone(args, tl.load_token(args.token_file)).run())
    print(json.dumps(stats))
    return 0 if stats["acked"] == stats["produced"] - 1 else 1


if __name__ == "__main__":
    sys.exit(main())
