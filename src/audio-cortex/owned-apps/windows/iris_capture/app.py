"""OwnedAppCaptureSource.windows: the Windows capture app (wire protocol v1 of jobs/audio-cortex/browser_ingest.py).

Runs as Drayden's own user from a per-user logon task (IrisOwnedCapture), like IrisAudioPipeHelper. It needs no admin
rights: WASAPI shared-mode mic capture and WASAPI loopback are ordinary user-level operations, gated only by
Settings > Privacy > Microphone > "Let desktop apps access your microphone" (already on, the live sender uses it).

States (per stream; "mic" and "outbound" are separate links, separate labels, never mixed)
  idle       the link to the box ingest is open (control only); the device is CLOSED; nothing is captured.
  capturing  the box ingest says accepting=true for this source (that is the box's single active-source selector),
             AND the call gate is open: if require_call_open is true, a call must be open (local CALL_OPEN file from
             `iris_capture_app.py call-open`, or "call_open": true in the server state). Only then is the device opened.
  standby    the box says accepting=false (another source is active, owned-app capture disabled, or the box-side
             Guest switch is on: reason "paused: guest_here is on"). Device CLOSED.
  paused     local 'Guest's here' (GUEST_HERE file in this folder or in the audio-features folder): devices CLOSED,
             queued frames discarded. Nothing is sent.
  stopped    STOP file present: devices closed, links closed, process stays alive only to notice STOP removal.

Recovery this app owns (and nobody else does): reconnect its own links to the box ingest (2 s reset after a session
that carried frames, doubling to 60 s), and reopen a capture device that errors (checked about once a second while capture is wanted).
Process restart after a crash is owned by Task Scheduler (RestartCount on the IrisOwnedCapture task). The PC pipe
helper, the watchdog and the receiver never touch this app.

Raw audio exists only in memory (bounded 5 s queues). No voiceprints, no recordings, no audio on disk.
"""
import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import APP_VERSION, SOURCE_ID
from . import wire
from .framer import Framer, Resampler, to_mono

RECONNECT_RESET_S = 2.0
RECONNECT_MAX_S = 60.0
QUEUE_FRAMES = 250          # 5 s of 20 ms frames per stream
STATUS_EVERY_S = 5.0
FLAG_POLL_S = 1.0
CALL_OPEN_MAX_AGE_S = 4 * 3600
# 2026-11-27 11:41 PM MST (call 36357d6c): keep devices open this long after the host stops accepting,
# while CALL_OPEN is present, so a box-pull recycle of a second or two does not release the mic.
DEVICE_HOLD_S = 20.0


def load_config(app_dir):
    p = Path(app_dir) / "iris_capture_config.json"
    cfg = {"ingest_url": None, "ticket_file": "ingest_ticket.txt", "outbound_enabled": True,
           "outbound_url": None, "outbound_same_ingest": False, "require_call_open": False,
           "guest_flag_paths": ["GUEST_HERE", r"C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\GUEST_HERE"],
           "capture_rate": 48000,
           # echo cancel (aec_stage.py, wraps echo_cancel.py): subtract the loopback ("outbound") stream from the mic. Off by default.
           "echo_cancel": False, "echo_cancel_strength": 8.0, "echo_cancel_floor": 0.03, "echo_cancel_linear": False}
    try:
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


class StreamPipe:
    """Device -> resampler -> framer -> bounded queue, for one labelled stream."""

    def __init__(self, stream, loop):
        self.stream, self.loop = stream, loop
        self.q = asyncio.Queue(maxsize=QUEUE_FRAMES)
        self.framer = Framer()
        self.res = None
        self.frames = 0
        self.dropped = 0
        self.seq = 0
        self.open = False      # gate: blocks arriving while closed are discarded
        self.aec = None        # AecStage on the mic pipe when echo_cancel is on (mic -> stage -> framer)
        self.ref_sink = None   # on the loopback pipe: the AecStage's add_ref (reference tap, after resample)
        self.flock = threading.Lock()

    def on_block(self, block, rate, t_first):
        if not self.open:
            return
        if self.res is None or self.res.in_rate != rate:
            self.res = Resampler(rate)
        x16 = self.res.process(to_mono(block))
        if self.ref_sink is not None:
            self.ref_sink(x16, t_first)
        if self.aec is not None:
            self.aec.add_mic(x16, t_first)        # frames come out of the AEC worker via emit_clean
            return
        frames = self.framer.push(x16, t_first)
        if frames:
            self.loop.call_soon_threadsafe(self._enqueue, frames)

    def emit_clean(self, t_first, x16):
        """AEC worker -> framer (same framer, same 20 ms frames, same queue as the no-AEC path)."""
        with self.flock:
            if not self.open:
                return
            frames = self.framer.push(x16, t_first)
        if frames:
            self.loop.call_soon_threadsafe(self._enqueue, frames)

    def _enqueue(self, frames):
        if not self.open:
            return
        for f in frames:
            if self.q.full():
                self.q.get_nowait()
                self.dropped += 1
            self.q.put_nowait(f)
            self.frames += 1

    def close(self):
        self.open = False
        self.seq = 0
        while not self.q.empty():
            self.q.get_nowait()
        if self.aec is not None:
            self.aec.reset()
        with self.flock:
            self.framer.reset()
        self.res = None


class CaptureApp:
    def __init__(self, app_dir, cfg=None, backend_factory=None, connect=None, platform="windows", source=SOURCE_ID):
        self.dir = Path(app_dir)
        self.cfg = cfg or load_config(app_dir)
        self.backend_factory = backend_factory or self._default_backends
        self.connect = connect
        self.platform = platform
        self.source = source
        self.server = {}         # stream -> last ready/state message
        self.fatal = {}          # stream -> reason (4401/4410): no reconnect
        self.state = {}          # stream -> idle | capturing | paused | stopped | standby
        self.backends = {}
        self.pipes = {}
        self.links = {}
        self.events = []

    # ---- helpers ------------------------------------------------------------------------------------------------
    @staticmethod
    def _default_backends(stream, on_block, rate):
        from .backends import LoopbackBackend, MicBackend
        return (MicBackend if stream == "mic" else LoopbackBackend)(on_block, rate=rate)

    def url_for(self, stream):
        if stream == "mic":
            # mic_enabled false = speaker-only (2026-11-27: the Brave page held the mic link on the live call)
            return self.cfg.get("ingest_url") if self.cfg.get("mic_enabled", True) else None
        if not self.cfg.get("outbound_enabled", True):
            return None
        if self.cfg.get("outbound_url"):
            return self.cfg["outbound_url"]
        return self.cfg.get("ingest_url") if self.cfg.get("outbound_same_ingest") else None

    def streams(self):
        return tuple(s for s in ("mic", "outbound") if self.url_for(s))

    def _flag(self, name):
        return (self.dir / name).exists()

    def guest_here(self):
        for p in self.cfg.get("guest_flag_paths", []):
            pp = Path(p)
            if not pp.is_absolute():
                pp = self.dir / pp
            if pp.exists():
                return True
        return False

    def call_open(self):
        p = self.dir / "CALL_OPEN"
        try:
            if time.time() - p.stat().st_mtime < CALL_OPEN_MAX_AGE_S:
                return True
        except OSError:
            pass
        return any(m.get("call_open") is True for m in self.server.values())

    def desired_state(self, stream):
        if self._flag("STOP"):
            return "stopped"
        if self.guest_here():
            return "paused"
        srv = self.server.get(stream) or {}
        held = getattr(self, "lost_accept_at", None)
        if held is None:
            self.lost_accept_at = held = {}
        if not srv.get("accepting"):
            if self.cfg.get("require_call_open") and self.call_open():
                t0 = held.get(stream)
                if t0 is None:
                    held[stream] = time.time()
                    t0 = held[stream]
                if time.time() - t0 < DEVICE_HOLD_S:
                    return "capturing"   # hold devices through a short pull drop
            return "standby"
        held.pop(stream, None)
        if self.cfg.get("require_call_open") and not self.call_open():
            return "idle"
        return "capturing"

    def log(self, msg):
        line = time.strftime("%Y-%m-%d %H:%M:%S") + " | " + msg
        self.events.append(line)
        del self.events[:-200]
        try:
            with open(self.dir / "iris_capture.log", "a", encoding="utf-8") as f:   # text events only, never audio
                f.write(line + "\n")
        except OSError:
            pass

    # ---- capture control (the only place devices are opened or closed) -----------------------------------------
    def apply_state(self):
        for s in self.streams():
            want = self.desired_state(s)
            if want != self.state.get(s):
                self.log(f"{s}: {self.state.get(s)} -> {want}")
            pipe = self.pipes.get(s)
            if pipe is None:
                continue
            if want == "capturing":
                pipe.open = True
                b = self.backends.get(s)
                if b is not None and not b.running:       # reopen_capture_device (owned here)
                    if b.error:
                        self.log(f"{s} device error: {b.error}; reopening")
                    self.backends.pop(s, None)
                    b = None
                if b is None:
                    b = self.backends[s] = self.backend_factory(s, pipe.on_block, self.cfg.get("capture_rate", 48000))
                    b.start()
            else:
                b = self.backends.pop(s, None)
                if b is not None:
                    b.stop()
                pipe.close()
            self.state[s] = want

    async def _control_loop(self):
        while True:
            self.apply_state()
            self._write_status()
            await asyncio.sleep(FLAG_POLL_S)

    def _write_status(self):
        try:
            tmp = self.dir / "status.json.tmp"
            tmp.write_text(json.dumps(self.status()), encoding="utf-8")
            os.replace(tmp, self.dir / "status.json")
        except OSError:
            pass

    def status(self):
        return {"source": self.source, "app_version": APP_VERSION, "t": time.time(), "running": True,
                "capturing": any(v == "capturing" for v in self.state.values()),
                "streams": {s: {"state": self.state.get(s), "frames": p.frames, "dropped": p.dropped,
                                "queued": p.q.qsize(), "link": self.links.get(s, "down"), "fatal": self.fatal.get(s),
                                "server_reason": (self.server.get(s) or {}).get("reason"),
                                "device": getattr(self.backends.get(s), "device_name", None),
                                **({"aec": p.aec.stats()} if p.aec is not None else {})}
                            for s, p in self.pipes.items()},
                "frame_format": {"codec": "pcm_s16le", "sample_rate": 16000, "channels": 1, "frame_ms": 20}}

    # ---- links to the box (reconnect_owned_app_link: owned here only) --------------------------------------------
    def _ticket(self):
        tf = Path(self.cfg.get("ticket_file") or "ingest_ticket.txt")
        if not tf.is_absolute():
            tf = self.dir / tf
        return tf.read_text(encoding="utf-8").strip()

    async def _open_ws(self, url):
        if self.connect:
            return await self.connect(url)
        from websockets.asyncio.client import connect
        return await connect(url, max_size=2 ** 16, compression=None, ping_interval=20, ping_timeout=60,
                             open_timeout=15)

    async def _link(self, stream):
        back = RECONNECT_RESET_S
        while True:
            if self._flag("STOP") or stream in self.fatal:
                self.links[stream] = "off"
                await asyncio.sleep(FLAG_POLL_S)
                continue
            sent, t_open = 0, time.time()
            ws = None
            try:
                ws = await self._open_ws(wire.ws_url(self.url_for(stream)))
                self.links[stream] = "up"
                await ws.send(wire.auth(self._ticket(), self.source, stream, APP_VERSION))
                sent = await self._session(ws, stream)
            except Exception as e:      # OSError, timeouts, websockets ConnectionClosed / handshake errors
                code = getattr(getattr(e, "rcvd", None), "code", None)
                if code in wire.FATAL_CLOSE:
                    self.fatal[stream] = wire.FATAL_CLOSE[code]
                    self.log(f"link {stream}: closed {code} {wire.FATAL_CLOSE[code]}; not reconnecting")
                else:
                    self.log(f"link {stream}: {type(e).__name__}: {str(e)[:120]}")
            self.links[stream] = "down"
            self.server.pop(stream, None)
            self.apply_state()                  # no server -> device closed
            back = RECONNECT_RESET_S if (sent or time.time() - t_open > 5) else min(RECONNECT_MAX_S, back * 2)
            await asyncio.sleep(back)

    async def _session(self, ws, stream):
        pipe = self.pipes[stream]
        clock = wire.Clock()
        sent = 0
        announced = False
        announced_aec = False

        async def reader():
            async for msg in ws:
                if isinstance(msg, (bytes, bytearray)):
                    continue                  # the box never sends audio to the app
                m = wire.parse(msg)
                if not m:
                    continue
                if m["type"] in ("ready", "state"):
                    self.server[stream] = m
                    self.apply_state()
                elif m["type"] == "tpong":
                    await ws.send(json.dumps(clock.pong(m)))

        async def pinger():
            n = 0
            while True:
                await ws.send(wire.tping())
                n += 1
                await asyncio.sleep(0.4 if n < 8 else 3.0)

        rtask, ptask = asyncio.ensure_future(reader()), asyncio.ensure_future(pinger())
        try:
            while not rtask.done():
                capturing = self.state.get(stream) == "capturing"
                aec_now = bool(pipe.aec is not None and pipe.aec.active)    # truthful: false after a canceller error
                if capturing and (not announced or aec_now != announced_aec):
                    b = self.backends.get(stream)
                    await ws.send(wire.capture(getattr(b, "rate", 48000), aec=aec_now, ns=False, agc=False,
                                               source=self.source, stream=stream))
                    announced, announced_aec = True, aec_now
                elif not capturing and announced:
                    await ws.send(wire.capture_stop())
                    announced = False
                try:
                    cap_t, pcm = await asyncio.wait_for(pipe.q.get(), timeout=0.25)
                except asyncio.TimeoutError:
                    continue
                if announced:
                    await ws.send(wire.pack_frame(pipe.seq, cap_t, pcm))
                    pipe.seq += 1
                    sent += 1
            rtask.result()                    # re-raise ConnectionClosed (carries the close code)
        finally:
            for t in (rtask, ptask):
                t.cancel()
            try:
                await ws.close()
            except Exception:
                pass
        return sent

    def _setup_aec(self):
        """echo_cancel on: mic pipe -> AecStage, fed by the loopback pipe. Needs both streams; otherwise stays off (logged)."""
        if not self.cfg.get("echo_cancel"):
            return
        mic, ref = self.pipes.get("mic"), self.pipes.get("outbound")
        if mic is None or ref is None:
            self.log("echo_cancel is on but needs both the mic and the loopback stream; leaving it off")
            return
        try:
            from .aec_stage import AecStage
            stage = AecStage(self.cfg, mic.emit_clean, self.log)
        except Exception as e:
            self.log(f"echo_cancel unavailable ({type(e).__name__}: {e}); mic is sent unprocessed, aec=false")
            return
        mic.aec, ref.ref_sink = stage, stage.add_ref
        self.log(f"echo_cancel ON strength={self.cfg.get('echo_cancel_strength')} floor={self.cfg.get('echo_cancel_floor')} "
                 f"linear={self.cfg.get('echo_cancel_linear')} (loopback stream is the reference; caveat: may clip words on double-talk)")

    async def run(self, until=None):
        loop = asyncio.get_running_loop()
        for s in self.streams():
            self.pipes[s] = StreamPipe(s, loop)
        self._setup_aec()
        self.log(f"start {self.source} v{APP_VERSION} streams={','.join(self.streams()) or 'none (no ingest_url)'}")
        tasks = [asyncio.ensure_future(self._control_loop())] + [asyncio.ensure_future(self._link(s))
                                                                 for s in self.streams()]
        try:
            if until is None:
                await asyncio.gather(*tasks)
            else:
                await until.wait()
        finally:
            for t in tasks:
                t.cancel()
            for b in self.backends.values():
                b.stop()
            self.backends.clear()
            for p in self.pipes.values():
                p.close()
                if p.aec is not None:
                    p.aec.stop()
            self.log("exit")
