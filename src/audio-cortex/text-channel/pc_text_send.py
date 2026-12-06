#!/usr/bin/env python3
"""Sender for the PC text channel: what a PC recognizer uses to hand recognized text + word timestamps to the local
text host (/up on 127.0.0.1:8792). It never opens a microphone and never reads audio.

Library:   s = TextSender(); await s.connect(); await s.send("final", "hello there", [{"word":"hello","start":..,"end":..}])
CLI:
  python pc_text_send.py tail-jsonl FILE [--from-start]   forward a recognizer's JSONL (stream_asr.py --out-jsonl or
                                                          word_asr-style {"kind","text","words"[,"unix_s"]} lines)
  python pc_text_send.py test "some words"                send one partial + final + empty final (smoke test)
Word times must be PC epoch seconds. A line whose word times look relative (< 1e9) gets them shifted by the line's
unix_s minus its last word end, and is flagged rel_time=True in the log.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]
import text_channel as TC  # noqa: E402
import pc_text_host as H  # noqa: E402  (up-token location only)


class TextSender:
    def __init__(self, port=TC.DEFAULT_PORT, token=None):
        self.url = f"ws://127.0.0.1:{TC.check_port(port)}/up"
        self.token = token or H.up_token(create=False)
        self.ws = None
        self.seq = 0

    async def connect(self):
        from websockets.asyncio.client import connect
        if not self.token:
            raise RuntimeError("no up-token (start pc_text_host.py run once)")
        self.ws = await connect(self.url, max_size=1 << 16, compression=None, open_timeout=5)
        await self.ws.send(json.dumps({"type": "auth", "role": "up", "token": self.token}))
        ready = json.loads(await asyncio.wait_for(self.ws.recv(), 5))
        if ready.get("type") != "ready":
            raise RuntimeError(f"text host refused: {ready}")
        return self

    async def send(self, kind, text, words=(), pc_unix_s=None):
        self.seq += 1
        msg = {"type": "words", "v": TC.V, "seq": self.seq, "kind": kind, "text": text or "",
               "words": [{"word": w["word"], "start": float(w["start"]), "end": float(w["end"])} for w in words],
               "pc_unix_s": pc_unix_s or time.time()}
        if TC.validate_words(msg) is None:
            raise ValueError("record does not validate")
        await self.ws.send(json.dumps(msg))
        ack = json.loads(await asyncio.wait_for(self.ws.recv(), 5))
        return ack.get("seq") == self.seq

    async def close(self):
        if self.ws:
            await self.ws.close()


def _norm_line(r):
    kind = r.get("kind")
    if kind not in TC.KINDS:
        return None
    t = float(r.get("unix_s") or time.time())
    ws = [w for w in (r.get("words") or []) if "start" in w and "end" in w and "word" in w]
    if ws and max(float(w["end"]) for w in ws) < 1e9:        # relative times: anchor the last word end at unix_s
        off = t - max(float(w["end"]) for w in ws)
        ws = [{"word": w["word"], "start": float(w["start"]) + off, "end": float(w["end"]) + off} for w in ws]
    return kind, (r.get("text") or ""), ws, t


async def tail_jsonl(path, from_start=False):
    s = await TextSender().connect()
    p = Path(path)
    pos = 0 if from_start or not p.exists() else p.stat().st_size
    while True:
        if p.exists() and p.stat().st_size > pos:
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(pos)
                for ln in fh:
                    try:
                        n = _norm_line(json.loads(ln))
                    except ValueError:
                        n = None
                    if n:
                        await s.send(*n)
                pos = fh.tell()
        await asyncio.sleep(0.05)


async def test(words):
    s = await TextSender().connect()
    now = time.time()
    ws = [{"word": w, "start": now + i * 0.3, "end": now + i * 0.3 + 0.25} for i, w in enumerate(words.split())]
    ok = [await s.send("partial", " ".join(words.split()[:2]), ws[:2]),
          await s.send("final", words, ws), await s.send("final", "", [])]
    await s.close()
    print(json.dumps({"acked": ok}))


def main(argv):
    if argv[:1] == ["tail-jsonl"] and len(argv) >= 2:
        asyncio.run(tail_jsonl(argv[1], "--from-start" in argv))
        return 0
    if argv[:1] == ["test"]:
        asyncio.run(test(argv[1] if len(argv) > 1 else "text channel smoke test"))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
