#!/usr/bin/env python3
"""Box receiver for the PC's audio door: RAW int16 16 kHz mono PCM (hello codec "pcm_s16le") or Opus (~16 kbps).

RAW mode added 2026-11-25 (about 12:35 AM MST), Drayden's 12:31 AM override on call cab8967e: the PC only captures
and sends; this box does ALL processing. The same DSP (weather/VAD/prosody/speech layer) runs here on the received
audio and its feature lines go to incoming/features-box-YYYYMMDD-HHMMSS.jsonl (numbers only; ingest.py reads them
like before). Raw samples stay in memory only (30 s ring), never on disk. They are also fanned out to local
consumers on 127.0.0.1:18795 (plain TCP, localhost only; 8790 is taken by box infrastructure): each message = <float64 LE PC capture epoch s of the first
sample><uint32 LE sample count><int16 LE mono 16 kHz samples>. A client that lags (queue of 5 s full) is dropped.
Nothing is sent to 18795 while 'Guest's here' is on (PC flag or box config guest_here); queued data is discarded.

Built 2026-11-24 (about 11:50 PM MST), voice call 8d6121ae.
Run with the audio-enrich venv (PyAV + websockets):  .venv/bin/python audio_receiver.py run
  run      connect (URL from config audio_url, else the newest sealed address on ntfy.sh), decode, feed the beat feed;
           refuses while audio_enrich_enabled or audio_stream_enabled is false; reconnects with backoff
  status   print /dev/shm/iris-audio/status.json

What it keeps (my choice, stated plainly):
  * Decoded PCM lives ONLY in this process's memory: a ring of the last ring_seconds (default 30 s, 16 kHz float32,
    about 1.9 MB) indexed by PC capture time. It is never written to disk; it is dropped on 'Guest's here', on
    disconnect and on exit.
  * At 30 Hz it publishes one small BEAT record per 33.3 ms of captured audio (capture epoch time, level in dBFS,
    speech yes/no from the same DSP as the PC, pitch when voiced) into /dev/shm/iris-audio/beats.json (RAM-backed
    tmpfs, last 3 s = 90 beats, atomic replace) plus status.json. No samples are in those files.
  * The thinking-box hook reads beats.json (fresh < 2 s) into the snapshot as the 'audio' stream. Beats carry PC
    capture times on the same epoch clock as text turns' "t", so a turn's span lines up with its beats; the measured
    clock offset (PC vs box) is reported in status so alignment can be corrected.
"""
import asyncio
import struct
import threading
from datetime import datetime
import json
import os
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "pc")]
import af_common  # noqa: E402
import audio_stream as AS  # noqa: E402
import iris_audio_dsp as D  # noqa: E402

SHM = Path(os.environ.get("IRIS_AUDIO_SHM", "/dev/shm/iris-audio"))
BEAT_S = 1.0 / 30.0
CONFIG = Path(os.environ.get("THINKING_BOX_CONFIG") or HERE.parent.parent / "config" / "thinking_box.json")


FAN_HDR = struct.Struct("<dI")
FAN_PORT = int(os.environ.get("IRIS_PCM_PORT", "18795"))



# --- reconnect logging (2026-11-27 4:54 PM, Drayden) -------------------------------------------
_LAST_DROP = {"t": None}


def _mark_drop():
    if _LAST_DROP["t"] is None:
        _LAST_DROP["t"] = time.time()


def _log_reconnect():
    t0 = _LAST_DROP["t"]
    gap = f"; outage {time.time() - t0:.1f} s" if t0 else ""
    _LAST_DROP["t"] = None
    try:
        with open(HERE / "logs" / "receiver.log", "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S MST") + f" | CONNECTED{gap}\n")
    except Exception:
        pass


# 2026-11-27 5:25 PM MST (Drayden): when latest_url returns None the retry loop used to stay
# silent after the 15-minute ntfy window. Log a throttled line, once per minute.
_NO_URL_LOG = {"t": 0.0}
NO_URL_LOG_INTERVAL_S = 60.0
NO_URL_MSG = "no sealed URL (PC sender not publishing)"


def _log_no_url(now=None, path=None, min_interval=None):
    """Write a throttled 'no sealed URL' line. Returns True if a line was written."""
    now = time.time() if now is None else float(now)
    interval = NO_URL_LOG_INTERVAL_S if min_interval is None else float(min_interval)
    if now - _NO_URL_LOG["t"] < interval:
        return False
    _NO_URL_LOG["t"] = now
    dest = Path(path) if path else (HERE / "logs" / "receiver.log")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S MST", time.localtime(now)) + " | " + NO_URL_MSG + "\n")
        return True
    except Exception:
        return False

class Fanout:
    """Localhost TCP fan-out of int16 PCM to local consumers (e.g. the streaming recognizer). Own thread + loop, so
    it survives receiver reconnects. publish() is thread-safe and never blocks the caller."""

    def __init__(self, host="127.0.0.1", port=FAN_PORT, max_queue=250):   # 250 x 20 ms = 5 s
        self.host, self.port, self.max_queue = host, port, max_queue
        self.loop = None
        self.clients = {}            # writer -> queue
        self.paused = False
        self.stats = {"clients": 0, "dropped_clients": 0, "sent_msgs": 0, "sent_bytes": 0, "ever_connected": 0}
        self.ready = threading.Event()

    def start(self):
        threading.Thread(target=lambda: asyncio.run(self._main()), name="pcm-fanout", daemon=True).start()
        self.ready.wait(5)
        return self

    async def _main(self):
        self.loop = asyncio.get_running_loop()
        srv = await asyncio.start_server(self._client, self.host, self.port)
        self.ready.set()
        async with srv:
            await srv.serve_forever()

    async def _client(self, reader, writer):
        q = asyncio.Queue(maxsize=self.max_queue)
        self.clients[writer] = q
        self.stats["ever_connected"] += 1
        self.stats["clients"] = len(self.clients)
        try:
            while True:
                msg = await q.get()
                if msg is None:
                    break
                writer.write(msg)
                await writer.drain()
                self.stats["sent_msgs"] += 1
                self.stats["sent_bytes"] += len(msg)
        except Exception:
            pass
        finally:
            self.clients.pop(writer, None)
            self.stats["clients"] = len(self.clients)
            try:
                writer.close()
            except Exception:
                pass

    def publish(self, cap_t, pcm_bytes):
        if self.paused or self.loop is None or not self.clients:
            return
        msg = FAN_HDR.pack(float(cap_t), len(pcm_bytes) // 2) + pcm_bytes
        self.loop.call_soon_threadsafe(self._fan, msg)

    def _fan(self, msg):
        if self.paused:
            return
        for w, q in list(self.clients.items()):
            if q.full():                       # lagging client: drop it
                self.stats["dropped_clients"] += 1
                self._drain(q)
                q.put_nowait(None)
                self.clients.pop(w, None)
                self.stats["clients"] = len(self.clients)
            else:
                q.put_nowait(msg)

    @staticmethod
    def _drain(q):
        while not q.empty():
            q.get_nowait()

    def set_paused(self, paused):
        self.paused = paused
        if paused and self.loop is not None:
            self.loop.call_soon_threadsafe(lambda: [self._drain(q) for q in self.clients.values()])


class BoxWriter:
    """Feature lines computed on the box -> incoming/features-box-*.jsonl (numbers only, never audio)."""

    def __init__(self, outdir, minutes=5.0):
        self.outdir, self.minutes, self.fh, self.opened = Path(outdir), minutes, None, 0.0

    def write(self, rec):
        now = time.time()
        if self.fh is None or now - self.opened >= self.minutes * 60:
            if self.fh:
                self.fh.close()
            self.outdir.mkdir(parents=True, exist_ok=True)
            self.fh = open(self.outdir / ("features-box-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".jsonl"), "a")
            self.opened = now
        self.fh.write(json.dumps(D.public(rec), separators=(",", ":")) + "\n")
        self.fh.flush()

    def close(self):
        if self.fh:
            self.fh.close()
        self.fh = None


def load_cfg(path=None):
    try:
        blk = json.loads(Path(path or CONFIG).read_text(encoding="utf-8")).get("audio_enrich") or {}
    except (OSError, ValueError):
        blk = {}
    return {"enabled": blk.get("audio_enrich_enabled") is True, "stream": blk.get("audio_stream_enabled") is True,
            "guest_here": blk.get("guest_here") is True, "audio_url": blk.get("audio_url"),
            "speech_enabled": blk.get("speech_enabled") is True,
            # fixed fallback until pings answer: ms ADDED to PC capture times (PC ~255 ms fast -> -255)
            "clock_offset_ms": None if blk.get("audio_clock_correction_ms") is None else -float(blk["audio_clock_correction_ms"]),
            "incoming_dir": str(blk.get("incoming_dir") or HERE / "incoming"),
            "ring_seconds": float(blk.get("audio_ring_seconds", 30.0))}


def _atomic(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")))
    os.replace(tmp, path)


class Ring:
    """In-memory PCM ring keyed by capture time (no disk)."""

    def __init__(self, seconds=30.0):
        self.n = int(seconds * AS.SR)
        self.buf = np.zeros(self.n, np.float32)
        self.w = 0            # total samples written
        self.t_end = None     # capture time just after the last written sample

    def write(self, x, t_start):
        k = len(x)
        if k == 0:
            return
        if self.t_end is not None and t_start - self.t_end > 0.03:     # gap: pad with silence to keep time aligned
            pad = min(int((t_start - self.t_end) * AS.SR), self.n)
            self.write(np.zeros(pad, np.float32), self.t_end)
        i = self.w % self.n
        first = min(k, self.n - i)
        self.buf[i:i + first] = x[:first]
        if k > first:
            self.buf[:k - first] = x[first:]
        self.w += k
        self.t_end = t_start + k / AS.SR

    def span(self, t0, t1):
        """Samples captured between t0 and t1 (epoch), if still in the ring."""
        if self.t_end is None:
            return np.zeros(0, np.float32)
        a = self.w - int(round((self.t_end - t0) * AS.SR))
        b = self.w - int(round((self.t_end - t1) * AS.SR))
        a, b = max(a, self.w - self.n, 0), min(b, self.w)
        if b <= a:
            return np.zeros(0, np.float32)
        idx = np.arange(a, b) % self.n
        return self.buf[idx]

    def clear(self):
        self.buf[:] = 0
        self.w = 0
        self.t_end = None


class Receiver:
    def __init__(self, ring_seconds=30.0, shm=SHM, write_files=True, fanout=None, writer=None, speech_enabled=True, fixed_offset_ms=None):
        self.ring = Ring(ring_seconds)
        self.dec = None                     # Opus decoder, made only if the PC says codec "opus"
        self.codec = "opus"
        self.fanout = fanout
        self.writer = writer                # BoxWriter or None
        self.speech_enabled = speech_enabled
        self.frames = deque(maxlen=200)     # (t, speech, f0) per 16 ms DSP frame
        self._new_proc()
        # PC-box clock offset (PC minus box, seconds). Capture times are converted to BOX time before the ring, beats,
        # feature lines, the 18795 fan-out and latency. Estimated NTP-style from tping/tpong over the WebSocket
        # (lowest-RTT samples of the last 30, smoothed); until then a fixed fallback from config.
        self.fixed_offset = None if fixed_offset_ms is None else float(fixed_offset_ms) / 1000.0
        self.clock = deque(maxlen=30)       # (rtt, offset)
        self.offset = None                  # smoothed estimate
        self.offset_source = "none"
        self.beats = deque(maxlen=90)
        self.next_beat_t = None
        self.t0 = None
        self.shm = shm
        self.write_files = write_files
        self.paused = False
        self.stats = {"packets": 0, "bytes": 0, "gaps": 0, "lat_ms": deque(maxlen=500), "connected": False,
                      "decode_cpu_s": 0.0, "audio_s": 0.0, "last_seq": None}

    def on_text(self, msg):
        try:
            m = json.loads(msg)
        except ValueError:
            return
        if m.get("type") == "hello":
            self.t0 = float(m["t0"])
            self.codec = m.get("codec", "opus")
            if self.writer is not None:
                self.writer.write({"type": "hello", "version": D.VERSION, "t": time.time(), "sr": D.SR,
                                   "speech_enabled": self.speech_enabled, "device": "box receiver (" + self.codec + ")",
                                   "note": "computed on the box from the PC audio door; feature numbers only"})
        elif m.get("type") == "paused":
            self.pause()
        elif m.get("type") == "tpong":
            now = time.time()
            try:
                b, pc = float(m["b"]), float(m["p"])
            except (KeyError, TypeError, ValueError):
                return
            rtt = now - b
            if 0 <= rtt < 5:
                self.clock.append((rtt, pc - (b + now) / 2.0))
                best = sorted(self.clock)[:max(1, len(self.clock) // 4)]       # lowest-RTT quarter
                est = float(np.median([o for _, o in best]))
                self.offset = est if self.offset is None or self.offset_source != "ping" else 0.8 * self.offset + 0.2 * est
                self.offset_source = "ping"
        elif m.get("type") == "resumed":
            self.resume()

    def pause(self):
        """'Guest's here': drop everything audio-derived that is held (ring, beats)."""
        self.paused = True
        self.ring.clear()
        self.beats.clear()
        self.frames.clear()
        self.next_beat_t = None
        self._new_proc()
        if self.fanout is not None:
            self.fanout.set_paused(True)
        if self.writer is not None:
            self.writer.write({"type": "mode", "t": time.time(), "guest_here": True, "note": "audio paused; box buffers cleared"})
        self._publish_beats()
        self._publish_status()

    def pc_minus_box(self):
        if self.offset_source == "ping" and self.offset is not None:
            return self.offset
        if self.fixed_offset is not None:
            self.offset_source = "fixed"
            return self.fixed_offset
        return 0.0

    def _new_proc(self):
        self.proc = D.Processor({"speech_enabled": self.speech_enabled})
        self.proc.frame_cb = lambda t, s, f: self.frames.append((t, bool(s), f))

    def resume(self):
        if self.paused and self.writer is not None:
            self.writer.write({"type": "mode", "t": time.time(), "guest_here": False, "note": "audio resumed"})
        self.paused = False
        if self.fanout is not None:
            self.fanout.set_paused(False)
        self._publish_status()

    def on_binary(self, msg, recv_t=None):
        if self.t0 is None or self.paused:
            return
        recv_t = recv_t or time.time()
        seq, cap_ms, payload = AS.unpack(msg)
        st = self.stats
        if st["last_seq"] is not None and seq != (st["last_seq"] + 1) & 0xFFFFFFFF:
            st["gaps"] += 1
        st["last_seq"] = seq
        st["packets"] += 1
        st["bytes"] += len(msg)
        cap_t = self.t0 + cap_ms / 1000.0 - self.pc_minus_box()
        c0 = time.thread_time()
        if self.codec == "pcm_s16le":
            pcm = payload[:len(payload) & ~1]
            x = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768.0
        else:
            if self.dec is None:
                self.dec = AS.OpusDecoder()
            x = self.dec.decode(payload)
            pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        if self.fanout is not None:
            self.fanout.publish(cap_t, pcm)
        self.ring.write(x, cap_t)
        for rec in self.proc.push(x.astype(np.float64), t_start=cap_t):
            if self.writer is not None:
                self.writer.write(rec)
        st["decode_cpu_s"] += time.thread_time() - c0
        st["audio_s"] += len(x) / AS.SR
        st["lat_ms"].append((recv_t - (cap_t + len(x) / AS.SR)) * 1000.0)   # end of packet audio -> decoded here
        self._make_beats()

    def _make_beats(self):
        if self.ring.t_end is None:
            return
        if self.next_beat_t is None:
            self.next_beat_t = self.ring.t_end - BEAT_S
        made = False
        while self.next_beat_t + BEAT_S <= self.ring.t_end:
            a, b = self.next_beat_t, self.next_beat_t + BEAT_S
            x = self.ring.span(a, b)
            lvl = float(10 * np.log10(np.mean(x.astype(np.float64) ** 2) + 1e-12)) if len(x) else None
            fr = [f for f in self.frames if a - 0.016 <= f[0] < b]
            sp = any(f[1] for f in fr)
            f0s = [f[2] for f in fr if f[2] == f[2]]
            self.beats.append([round(a, 3), None if lvl is None else round(lvl, 1), int(sp),
                               round(float(np.median(f0s)), 1) if f0s else None])
            self.next_beat_t = b
            made = True
        if made:
            self._publish_beats()

    def _publish_beats(self):
        if self.write_files:
            _atomic(self.shm / "beats.json", {"schema": "iris-audio-beats/1", "written": time.time(), "paused": self.paused,
                                              "fields": ["t_capture", "level_dbfs", "speech", "f0_hz"],
                                              "beats": list(self.beats)})

    def summary(self):
        lat = sorted(self.stats["lat_ms"])
        st = self.stats
        return {"connected": st["connected"], "paused": self.paused, "packets": st["packets"], "bytes": st["bytes"],
                "gaps": st["gaps"], "audio_s": round(st["audio_s"], 2),
                "latency_ms_p50": round(lat[len(lat) // 2], 1) if lat else None,
                "latency_ms_p95": round(lat[int(len(lat) * 0.95)], 1) if lat else None,
                "bytes_per_beat": round(st["bytes"] / (st["audio_s"] * 30), 1) if st["audio_s"] else None,
                "codec": self.codec, "bytes_per_s": round(st["bytes"] / st["audio_s"], 1) if st["audio_s"] else None,
                "process_cpu_ms_per_audio_s": round(1000 * st["decode_cpu_s"] / st["audio_s"], 2) if st["audio_s"] else None,
                "decode_cpu_ms_per_audio_s": round(1000 * st["decode_cpu_s"] / st["audio_s"], 2) if st["audio_s"] else None,
                "fanout": dict(self.fanout.stats, port=self.fanout.port, paused=self.fanout.paused) if self.fanout else None,
                "ring_seconds": self.ring.n / AS.SR,
                "clock": {"pc_minus_box_ms": round(1000 * self.pc_minus_box(), 1), "source": self.offset_source,
                          "samples": len(self.clock),
                          "min_rtt_ms": round(1000 * min(r for r, _ in self.clock), 1) if self.clock else None,
                          "raw_last_offset_ms": round(1000 * self.clock[-1][1], 1) if self.clock else None},
                "note": "times are box clock: PC capture time minus the PC-box offset; latency = box receive - capture end"}

    def _publish_status(self):
        if self.write_files:
            _atomic(self.shm / "status.json", dict(self.summary(), written=time.time()))

    async def run(self, url, token, stop=None, cfg_fn=None):
        from websockets.asyncio.client import connect
        ws_url = url.replace("https://", "wss://").replace("http://", "ws://").rstrip("/") + "/audio"
        last_status = 0.0
        async with connect(ws_url, additional_headers={"Authorization": "Bearer " + token}, max_size=2 ** 16,
                           compression=None, open_timeout=15,
                           ping_interval=20, ping_timeout=60) as ws:  # 2026-11-27 4:54 PM: 60 s keepalive (was default 20 s)
            self.stats["connected"] = True
            _log_reconnect()

            async def pinger():
                while True:
                    try:
                        await ws.send(json.dumps({"type": "tping", "b": time.time()}))
                    except Exception:
                        return
                    await asyncio.sleep(2.0 if len(self.clock) >= 10 else 0.5)
            ping_task = asyncio.create_task(pinger())
            try:
                async for msg in ws:
                    if isinstance(msg, bytes):
                        self.on_binary(msg)
                    else:
                        self.on_text(msg)
                    if time.time() - last_status > 1.0:
                        last_status = time.time()
                        if cfg_fn:
                            c = cfg_fn()
                            if not (c["enabled"] and c["stream"]):
                                break
                            if c["guest_here"] and not self.paused:
                                self.pause()          # box-side 'Guest's here': drop and hold nothing
                                self.box_paused = True
                            elif not c["guest_here"] and getattr(self, "box_paused", False):
                                self.box_paused = False
                                self.resume()
                        self._publish_status()
                    if stop is not None and stop.is_set():
                        break
            finally:
                ping_task.cancel()
                self.stats["connected"] = False
                self.ring.clear()
                for rec in self.proc.flush():
                    if self.writer is not None and not self.paused:
                        self.writer.write(rec)
                if self.writer is not None:
                    self.writer.close()
                self._publish_status()


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        try:
            print((SHM / "status.json").read_text())
        except OSError:
            print("no receiver status")
        return 0
    if cmd == "run":
        cfg = load_cfg()
        if not (cfg["enabled"] and cfg["stream"]):
            print("audio_enrich_enabled/audio_stream_enabled is false: not receiving")
            return 2
        token = (HERE / "secrets" / "features_token.txt").read_text().strip()
        fan = Fanout().start()
        back = 2.0
        while True:
            cfg = load_cfg()
            if not (cfg["enabled"] and cfg["stream"]):
                return 0
            r = None
            try:
                url = cfg.get("audio_url") or af_common.latest_url(token)
                if url:
                    r = Receiver(cfg["ring_seconds"], fanout=fan, writer=BoxWriter(cfg["incoming_dir"]),
                                 speech_enabled=cfg["speech_enabled"] and not cfg["guest_here"],
                                 fixed_offset_ms=cfg.get("clock_offset_ms"))
                    fan.set_paused(cfg["guest_here"])
                    asyncio.run(r.run(url, token, cfg_fn=load_cfg))
                    back = 2.0
                else:
                    # 2026-11-27 5:25 PM: do not stay silent when the PC is not publishing a URL
                    _log_no_url()
            except Exception as e:
                with open(HERE / "logs" / "receiver.log", "a") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S MST") + f" | {type(e).__name__}: {str(e)[:100]}\n")
            # 2026-11-27 4:54 PM (Drayden): a session that carried audio resets the wait to 2 s,
            # so repeated drops no longer leave every reconnect stuck at the 60 s maximum.
            if r is not None and r.stats.get("packets", 0) > 0:
                back = 2.0
                _mark_drop()
            time.sleep(back)
            back = min(60.0, back * 2)
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
