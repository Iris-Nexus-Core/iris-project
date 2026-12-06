#!/usr/bin/env python3
"""Box side of the PC text channel: dials the PC text host's /text route (outbound, like the audio pull) and writes
the records in stream_box's words.jsonl shape to its OWN file, /dev/shm/iris-audio/words_pc.jsonl. It never opens,
reads or writes words.jsonl, words_iris.jsonl, the fan-out ports or any PCM. Built 2026-12-03 ~6:05 PM MST.

  python pc_text_pull.py run [--url https://<pc text tunnel>] [--once-seconds N]
  python pc_text_pull.py status

While connected it appends an empty final about once a second, as stream_box does in silence, so the shadow
watcher's turn close (empty final after the last word) behaves the same. Keeps about the last 5 minutes.
Whether the voice loop USES this file is decided only by config/mic_text_source.json (default OFF).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]
import text_channel as TC  # noqa: E402

SHM = Path(os.environ.get("IRIS_TEXT_SHM") or "/dev/shm/iris-audio")
WORDS_PC = Path(os.environ.get("IRIS_WORDS_PC") or SHM / "words_pc.jsonl")
STATUS = Path(os.environ.get("IRIS_TEXT_PULL_STATUS") or SHM / "pc_text_pull_status.json")
ADDR_CACHE = SHM / "text_address.txt"
TOKEN_PATH = Path(os.environ.get("IRIS_FEATURES_TOKEN") or "/workspace/iris/jobs/audio-enrich/secrets/features_token.txt")
STOP = HERE / "state" / "TEXT_PULL_STOP"
KEEP_S, HEARTBEAT_S = 300.0, 1.0
_AUDIO_FILES = {"words.jsonl", "words_iris.jsonl"}


class TextPull:
    def __init__(self, url=None, token=None, words_path=WORDS_PC, status_path=STATUS):
        if Path(words_path).name in _AUDIO_FILES:
            raise SystemExit("refusing to write a recognizer's word log; the text channel has its own file")
        self.url, self.words, self.status_path = url, Path(words_path), Path(status_path)
        self.token = token
        self.after = 0
        self.stats = {"connects": 0, "records": 0, "finals": 0, "heartbeats": 0, "last_error": None, "connected": False}

    def _tok(self):
        return self.token or TOKEN_PATH.read_text().strip()

    def discover(self):
        if self.url:
            return self.url
        try:
            u = TC.latest_address(self._tok())
            if u:
                ADDR_CACHE.write_text(u)
                return u
        except Exception as e:
            self.stats["last_error"] = f"discover {type(e).__name__}"
        try:
            return ADDR_CACHE.read_text().strip() or None
        except OSError:
            return None

    def _append(self, rec):
        self.words.parent.mkdir(parents=True, exist_ok=True)
        with self.words.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _trim(self, now):
        try:
            lines = self.words.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        keep = [ln for ln in lines if _t(ln) >= now - KEEP_S]
        if len(keep) < len(lines):
            tmp = self.words.with_suffix(".tmp")
            tmp.write_text("".join(ln + "\n" for ln in keep), encoding="utf-8")
            os.replace(tmp, self.words)

    def _status(self):
        st = dict(self.stats, after_seq=self.after, file=str(self.words), t=time.time())
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.status_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(st))
        os.replace(tmp, self.status_path)

    def on_message(self, raw, now=None):
        """Returns True if a record was written. Binary is never accepted."""
        if not isinstance(raw, str):
            raise ConnectionAbortedError("binary on the text channel")
        try:
            m = json.loads(raw)
        except ValueError:
            return False
        rec = TC.validate_words(m)
        if rec is None:
            return False
        if rec["seq"] <= self.after:
            return False                      # duplicate after a resend
        self.after = rec["seq"]
        self._append(TC.to_box_record(rec, now or time.time()))
        self.stats["records"] += 1
        self.stats["finals"] += rec["kind"] == "final"
        return True

    async def run(self, once_seconds=None):
        from websockets.asyncio.client import connect
        t_end = time.time() + once_seconds if once_seconds else None
        back = 2.0
        while not STOP.exists() and (t_end is None or time.time() < t_end):
            url = self.discover()
            try:
                if not url:
                    raise ConnectionError("no text host address")
                ws_url = url.replace("https://", "wss://").replace("http://", "ws://").rstrip("/") + "/text"
                async with connect(ws_url, max_size=1 << 16, compression=None, open_timeout=15,
                                   ping_interval=5, ping_timeout=10) as ws:
                    await ws.send(json.dumps({"type": "auth", "role": "text", "ticket": TC.mint_ticket(self._tok())}))
                    ready = json.loads(await asyncio.wait_for(ws.recv(), 10))
                    if ready.get("type") != "ready":
                        raise ConnectionError("not ready")
                    await ws.send(json.dumps({"type": "hello", "after_seq": self.after}))
                    self.stats["connects"] += 1
                    self.stats["connected"] = True
                    back = 2.0
                    last_hb = last_trim = time.time()
                    while not STOP.exists() and (t_end is None or time.time() < t_end):
                        try:
                            raw = await asyncio.wait_for(ws.recv(), HEARTBEAT_S)
                            self.on_message(raw)
                        except asyncio.TimeoutError:
                            pass
                        now = time.time()
                        if now - last_hb >= HEARTBEAT_S:
                            self._append({"kind": "final", "box_unix_s": now, "text": "", "words": [],
                                          "source": "pc_text", "heartbeat": True})
                            self.stats["heartbeats"] += 1
                            last_hb = now
                        if now - last_trim >= 30:
                            self._trim(now)
                            last_trim = now
                        self._status()
            except Exception as e:
                self.stats["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            self.stats["connected"] = False
            self._status()
            await asyncio.sleep(back)
            back = min(30.0, back * 2)


def _t(ln):
    try:
        return float(json.loads(ln).get("box_unix_s") or 0)
    except ValueError:
        return 0.0


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "run":
        url = argv[argv.index("--url") + 1] if "--url" in argv else None
        once = float(argv[argv.index("--once-seconds") + 1]) if "--once-seconds" in argv else None
        asyncio.run(TextPull(url).run(once))
        return 0
    if cmd == "status":
        print(STATUS.read_text() if STATUS.exists() else "no status (text pull not running)")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
