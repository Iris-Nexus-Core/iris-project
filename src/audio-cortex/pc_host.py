#!/usr/bin/env python3
"""PC-hosted capture host: the capture page, the ingest WebSocket (page and apps) and a ticket-authed PULL endpoint that
the box dials into. Runs as a plain user-level process on Drayden's PC (not a service, nothing persistent).

Created 2026-11-27, about 6:50 PM MST (America/Phoenix), Drayden, voice call 7af6abd8 (option 3, approved 6:42 PM).
It reuses browser_ingest.BrowserCaptureSource unchanged except for two hooks (gate, pull_handler).

Serves on 127.0.0.1:<port> (8790):
    GET  /                the capture page (secure context on http://localhost:8790 and through the tunnel)
    WS   /ws              wire protocol v1 for the page and the apps (auth ticket scope "page")
    WS   /pull            the box connects here (auth ticket scope "pull")
Gate (who may speak): audio is accepted ONLY while the box is connected to /pull AND its last "accept" message (sent about
once a second, only while the box's own selector says active_source == pc_hosted_pull, enabled, Guest not here) is fresh,
AND the PC's GUEST_HERE flag file is absent. Otherwise the page shows Standby and never opens the microphone. So this host
cannot capture anything while the box is not pulling, whatever the page does.
Raw audio stays in memory (30 s ring, dropped on disconnect/pause). Logs and status hold metadata only.

Pull protocol (box -> host text, host -> box text/binary):
    box  {"type":"auth","ticket":"<pull ticket>","role":"pull"}          host {"type":"ready","role":"pull","format":{...}}
    box  {"type":"accept","accepting":bool,"reason":str}  every ~1 s    (the host's gate)
    box  {"type":"probe","frames":N}  -> host {"type":"probe_start"}, N synthetic 440 Hz frames (NOT the mic, not gated),
                                         {"type":"probe_end","n":N}
    box  {"type":"tping","c":ms}      -> host {"type":"tpong","c":ms,"s":ms}
    host BINARY frames when accepting: <float64 LE cap epoch s><uint32 LE count><int16 LE samples>  (same as the fan-out)
Close codes: 4401 unauthorized, 4410 replaced by a newer box connection.

  python pc_host.py run [--port 8790] [--tunnel-log FILE] [--dir DIR]   run in the foreground
  python pc_host.py open-page                                          mint a local page ticket and open it in the browser
  python pc_host.py status | stop
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
DIR = Path(os.environ.get("IRIS_CORTEX_HOST_DIR") or HERE)
os.environ.setdefault("IRIS_AUDIO_CORTEX_CONFIG", str(DIR / "host_config.json"))
os.environ.setdefault("IRIS_AUDIO_CORTEX_SECRET", str(DIR / "secrets" / "host_secret.txt"))
os.environ.setdefault("IRIS_AUDIO_CORTEX_LOG", str(DIR / "logs" / "host.log"))
os.environ.setdefault("IRIS_AUDIO_CORTEX_STATUS", str(DIR / "state" / "host_status.json"))
os.environ.setdefault("IRIS_AUDIO_CORTEX_CALL_END_FLAG", str(DIR / "state" / "CALL_END"))

import browser_ingest as B  # noqa: E402
import cortex_seal as SEAL  # noqa: E402
from capture_source import FAN_HDR, FRAME_FORMAT  # noqa: E402

URL_RX = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
ACCEPT_STALE_S = 15.0     # was 5: the PC is often CPU-saturated during a call (call capture), which flapped the pull at 7:32-7:47 PM


class PullGate:
    """Same shape as SourceSelector: .state()."""

    def __init__(self, guest_flag=None, stale=ACCEPT_STALE_S):
        self.guest_flag = Path(guest_flag) if guest_flag else None
        self.stale = stale
        self.puller = None
        self.accept = False
        self.reason = "box is not pulling"
        self.accept_t = 0.0

    def state(self):
        if self.guest_flag is not None and self.guest_flag.exists():
            return {"accepting": False, "reason": "paused: GUEST_HERE flag is on", "active_source": "pc_hosted_pull"}
        if self.puller is None:
            return {"accepting": False, "reason": "standby: the box is not pulling", "active_source": "pc_hosted_pull"}
        if time.time() - self.accept_t > self.stale:
            return {"accepting": False, "reason": "standby: no fresh accept from the box", "active_source": "pc_hosted_pull"}
        if not self.accept:
            return {"accepting": False, "reason": "standby: " + self.reason, "active_source": "pc_hosted_pull"}
        return {"accepting": True, "reason": "active", "active_source": "pc_hosted_pull"}


class PullEndpoint:
    def __init__(self, src_getter, gate, secret_path=None, log=None):
        self.src_getter, self.gate, self.secret_path = src_getter, gate, secret_path
        self.log = log or (lambda m: None)
        self.stats = {"connections": 0, "auth_fail": 0, "frames_sent": 0, "dropped": 0, "probes": 0}
        self.fail = 0

    def _box_ticket_ok(self, ticket):
        # a pull ticket minted by the box from the shared features token (cortex_seal.mint_pull_ticket)
        for p in (os.environ.get("IRIS_FEATURES_TOKEN"), str(HERE.parent / "audio-features" / "features_token.txt")):
            try:
                if p and Path(p).exists():
                    return SEAL.verify_pull_ticket(Path(p).read_text().strip(), ticket)
            except OSError:
                pass
        return False

    async def handler(self, ws, play=False):
        try:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 5))
        except Exception:
            await ws.close(4400, "auth required")
            return
        if msg.get("type") != "auth" or not (B.verify_ticket(msg.get("ticket"), secret_path=self.secret_path, scope="pull")
                                             or self._box_ticket_ok(msg.get("ticket"))):
            self.stats["auth_fail"] += 1
            self.fail += 1
            self.log("pull auth refused")
            await asyncio.sleep(min(5.0, 0.5 * self.fail))
            await ws.close(4401, "unauthorized")
            return
        self.fail = 0
        if play:                                  # 2026-12-01: /play return line, box -> PC speakers (never touches the pull gate)
            return await self._play(ws)
        old = self.gate.puller
        self.gate.puller = ws
        self.gate.accept, self.gate.reason, self.gate.accept_t = False, "waiting for the box's accept", time.time()
        self.stats["connections"] += 1
        self.log("box connected to /pull")
        if old is not None:
            try:
                await old.close(4410, "replaced")
            except Exception:
                pass
        q = asyncio.Queue(maxsize=250)
        src = self.src_getter()
        off = src.on_frames(lambda cap_t, pcm: self._enqueue(q, cap_t, pcm))
        sender = asyncio.create_task(self._send(ws, q))
        try:
            await ws.send(json.dumps({"type": "ready", "role": "pull", "v": 1, "format": FRAME_FORMAT.as_dict()}))
            async for m in ws:
                if isinstance(m, (bytes, bytearray)):
                    continue
                await self._on_text(ws, m)
        except Exception as e:
            self.log(f"pull connection ended: {type(e).__name__}")
        finally:
            off()
            sender.cancel()
            if self.gate.puller is ws:
                self.gate.puller = None
                self.gate.accept = False
                self.log("box disconnected from /pull")

    async def _play(self, ws):
        """Return line (2026-12-01, Drayden t3322u/t3325u): the box dials /play (same pull ticket), sends
        {"type":"play","sr":N} then int16 mono PCM binary chunks, then {"type":"play_end"}. Played on the default
        output device with sounddevice; without sounddevice (box stand-in) the bytes are only counted."""
        self.stats.setdefault("play_bytes", 0)
        await ws.send(json.dumps({"type": "ready", "role": "play", "v": 1}))
        self.log("box connected to /play")
        sr, out, got = 22050, None, 0
        try:
            import sounddevice as sd
        except Exception:
            sd = None
        try:
            async for m in ws:
                if isinstance(m, (bytes, bytearray)):
                    got += len(m); self.stats["play_bytes"] += len(m)
                    if sd is not None:
                        if out is None:
                            out = sd.RawOutputStream(samplerate=sr, channels=1, dtype="int16"); out.start()
                        await asyncio.to_thread(out.write, bytes(m))
                    continue
                try:
                    c = json.loads(m)
                except ValueError:
                    continue
                if c.get("type") == "play":
                    sr = int(c.get("sr") or 22050)
                elif c.get("type") == "play_end":
                    await ws.send(json.dumps({"type": "played", "bytes": got, "device": "default" if sd else "none (counted only)"}))
                    got = 0
        except Exception as e:
            self.log(f"play connection ended: {type(e).__name__}")
        finally:
            if out is not None:
                try:
                    out.stop(); out.close()
                except Exception:
                    pass

    def _enqueue(self, q, cap_t, pcm):
        if q.full():
            self.stats["dropped"] += 1
            return
        q.put_nowait(FAN_HDR.pack(float(cap_t), len(pcm) // 2) + pcm)

    async def _send(self, ws, q):
        try:
            while True:
                msg = await q.get()
                if not self.gate.state()["accepting"]:
                    continue                     # belt and braces: never forward while not accepting
                await ws.send(msg)
                self.stats["frames_sent"] += 1
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    async def _on_text(self, ws, raw):
        try:
            m = json.loads(raw)
        except ValueError:
            return
        t = m.get("type")
        if t == "accept":
            self.gate.accept = m.get("accepting") is True
            self.gate.reason = str(m.get("reason") or "box says standby")[:80]
            self.gate.accept_t = time.time()
        elif t == "tping":
            await ws.send(json.dumps({"type": "tpong", "c": m.get("c"), "s": time.time() * 1000.0}))
        elif t == "probe":
            n = max(1, min(int(m.get("frames") or 50), 500))
            self.stats["probes"] += 1
            await ws.send(json.dumps({"type": "probe_start", "n": n}))
            t0 = time.time()
            for k in range(n):
                pcm = struct.pack("<320h", *[int(0.3 * 32767 * math.sin(2 * math.pi * 440.0 * (k * 320 + i) / 16000)) for i in range(320)])
                await ws.send(FAN_HDR.pack(t0 + k * 0.02, 320) + pcm)
                await asyncio.sleep(0.002)
            await ws.send(json.dumps({"type": "probe_end", "n": n}))


class Host:
    def __init__(self, port=8790, directory=None, guest_flag=None):
        self.dir = Path(directory or DIR)
        for sub in ("logs", "state", "secrets"):
            (self.dir / sub).mkdir(parents=True, exist_ok=True)
        cfgp = Path(os.environ["IRIS_AUDIO_CORTEX_CONFIG"])
        if not cfgp.exists():
            cfgp.write_text(json.dumps({"_doc": "PC capture host config (metadata only). Created 2026-11-27 6:50 PM MST.",
                                        "active_source": "pc_hosted_pull",
                                        "browser_capture": {"enabled": True, "listen_host": "127.0.0.1", "listen_port": port,
                                                            "route_to_recognizer": False, "echo_cancellation_default": True,
                                                            "allow_echo_cancel_off": True, "aec_off_also_disables_ns_agc": True}}))
        self.gate = PullGate(guest_flag)
        self.src = None
        self.pull = PullEndpoint(lambda: self.src, self.gate, secret_path=os.environ["IRIS_AUDIO_CORTEX_SECRET"], log=lambda m: B.log(m, os.environ["IRIS_AUDIO_CORTEX_LOG"]))
        self.src = B.BrowserCaptureSource(cfgp, os.environ["IRIS_AUDIO_CORTEX_SECRET"], os.environ["IRIS_AUDIO_CORTEX_STATUS"],
                                          os.environ["IRIS_AUDIO_CORTEX_LOG"], gate=self.gate, pull_handler=self.pull.handler)

    def start(self):
        self.src.start()
        return self

    def stop(self):
        self.src.stop()

    def mint_pull_ticket(self, ttl=1800):
        return B.mint_ticket(ttl, secret_path=os.environ["IRIS_AUDIO_CORTEX_SECRET"], scope="pull")

    def mint_page_ticket(self, ttl=21600):
        return B.mint_ticket(ttl, secret_path=os.environ["IRIS_AUDIO_CORTEX_SECRET"], scope="page")


def tunnel_url(log_path):
    try:
        m = URL_RX.findall(Path(log_path).read_text(errors="ignore"))
        return m[-1] if m else None
    except OSError:
        return None


def _default_browser_exe():
    """Windows: the default browser's exe from the registry, so the URL fragment (#t=ticket) survives.
    webbrowser.open / ShellExecute can strip the fragment for some browsers (Brave did, 2026-11-27)."""
    if os.name != "nt":
        return None
    try:
        import winreg, shlex
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice")
        progid = winreg.QueryValueEx(k, "ProgId")[0]
        c = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + r"\shell\open\command")
        cmd = winreg.QueryValueEx(c, "")[0]
        exe = cmd.strip().split('"')[1] if cmd.strip().startswith('"') else cmd.split()[0]
        return exe if os.path.exists(exe) else None
    except Exception:
        return None


def _open_url(url):
    """Launch the default browser's exe directly with the full URL; fall back to webbrowser.open."""
    exe = _default_browser_exe()
    if exe:
        import subprocess
        subprocess.Popen([exe, url], close_fds=True)
        return
    import webbrowser
    webbrowser.open(url)


def main(argv):
    cmd = argv[0] if argv else "status"
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8790
    tlog = argv[argv.index("--tunnel-log") + 1] if "--tunnel-log" in argv else None
    if "--dir" in argv:
        os.environ["IRIS_CORTEX_HOST_DIR"] = argv[argv.index("--dir") + 1]
    if cmd == "run":
        guest = os.environ.get("IRIS_CORTEX_GUEST_FLAG") or str(HERE.parent / "audio-features" / "GUEST_HERE")
        h = Host(port, guest_flag=guest).start()
        (DIR / "state" / "host.pid").write_text(str(os.getpid()))
        token = None
        for p in (os.environ.get("IRIS_FEATURES_TOKEN"), str(HERE.parent / "audio-features" / "features_token.txt")):
            if p and Path(p).exists():
                token = Path(p).read_text().strip()
                break
        B.log(f"host up on 127.0.0.1:{port}; seal publishing {'on' if token and tlog else 'off'}", os.environ["IRIS_AUDIO_CORTEX_LOG"])
        last = 0.0
        last_url = None
        next_chk = 0.0
        retry_at = 0.0
        stop = DIR / "state" / "STOP"
        if stop.exists():
            stop.unlink()
        while h.src.running and not stop.exists():
            time.sleep(1)
            now = time.time()
            if token and tlog and now >= next_chk:
                next_chk = now + 10
                url = tunnel_url(tlog)
                # publish when the address changed or every 20 min (was every 2 min: that burned ntfy's daily cap, HTTP 429)
                if url and now >= retry_at and (url != last_url or now - last > 1200):
                    try:
                        SEAL.publish(token, {"type": "cortex-pull", "url": url, "pull_ticket": h.mint_pull_ticket(1800)})
                        last, last_url = now, url
                    except Exception as e:
                        code = getattr(e, "code", None)
                        B.log(f"seal publish failed: {type(e).__name__} {code or ''}".strip(), os.environ["IRIS_AUDIO_CORTEX_LOG"])
                        # 429 = ntfy daily cap: stop hammering. The box mints its own tickets and reuses the last address.
                        retry_at = now + (1800 if code == 429 else 120)
        if token and tlog:
            try:
                SEAL.publish(token, {"type": "cortex-pull-stop"})
            except Exception:
                pass
        h.stop()
        return 0
    if cmd == "open-page":
        h = Host(port)
        _open_url(f"http://localhost:{port}/#t={h.mint_page_ticket()}")     # ticket goes straight to the browser, never printed
        print("opened the capture page in the default browser (ticket not shown)")
        return 0
    if cmd == "write-ticket":
        # 2026-11-27: per-call-start pass for IrisCapture. Written to the file only (never printed or logged).
        out = Path(argv[argv.index("--out") + 1])
        ttl = int(argv[argv.index("--ttl") + 1]) if "--ttl" in argv else 21600
        tmp = out.with_suffix(".tmp")
        tmp.write_text(B.mint_ticket(ttl, secret_path=os.environ["IRIS_AUDIO_CORTEX_SECRET"], scope="page"), encoding="utf-8")
        os.replace(tmp, out)
        print("ticket written (not shown)")
        return 0
    if cmd == "stop":
        (DIR / "state").mkdir(parents=True, exist_ok=True)
        (DIR / "state" / "STOP").write_text("stop")
        print("STOP file written; the host exits within a second")
        return 0
    if cmd == "status":
        try:
            print((DIR / "state" / "host_status.json").read_text())
        except OSError:
            print("no status (host not running)")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
