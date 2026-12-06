#!/usr/bin/env python3
r"""Iris audio enrichment - PC side (capture + features + doors). Copied to the PC 2026-11-24 ~11:44 PM MST;
only --probe and --selftest have been run there. Live mic capture waits for Drayden's go after the call.

Built 2026-11-24 (about 11:25 PM MST) at Drayden's direction on voice call 8d6121ae.

What it does
  * Opens the microphone in Windows SHARED mode (same way capture_call.py does; does not stop, restart or touch the
    call capture), resamples to 16 kHz mono in memory.
  * Every 16 ms frame: voice-activity decision; non-speech frames -> ambient sketch; speech frames -> Wiener-cleaned
    speech stream -> prosody (only if the speech layer is ON; default OFF).
  * Writes ONLY feature numbers as JSON lines into outbox\\features-YYYYMMDD-HHMMSS.jsonl (new file every
    --minutes-per-file). One ~400-byte "ambient" line per second, plus one "speech_segment" line per utterance when the
    speech layer is ON. No audio is written anywhere, no words (no speech-to-text), no voiceprints or speaker identity.
  * Audio lives only in memory for about 50 ms per frame and is discarded.
  * Without --serve: no network. With --serve the box pulls the .jsonl lines every 30 s (features_poller.py) and,
    with --stream, receives 16 kbps Opus packets (audio_receiver.py). See README.

Usage (on the PC, from this folder, with this folder's own .venv\\Scripts\\python.exe):
  python audio_features_pc.py --probe          list input devices and exit (opens nothing)
  python audio_features_pc.py --selftest       synthetic signals only, no microphone; prints a summary
  python audio_features_pc.py                  run until a file named STOP appears in this folder or Ctrl+C
  python audio_features_pc.py --speech         also emit prosody (anyone in the room: needs their consent)
  python audio_features_pc.py --speech --serve --stream --tunnel
                                               + doors server: measurement door and Opus audio door (16 kbps)
                                                 behind its own token and quick tunnel (after 11:46 PM MST rule change:
                                                 compressed audio may cross; raw audio never does)
'Guest's here' switch: while a file named GUEST_HERE exists in this folder (guest_on.bat creates it, guest_off.bat
removes it) the speech layer is paused: no prosody is computed and no speech_segment lines are written. The ambient
layer keeps running. Plain flag only: no voiceprint, no speaker identification. Checked about once a second.
The flag also pauses the Opus audio stream: nothing is sent while it is on.
Requirements: see requirements.txt (numpy, sounddevice; av + websockets for --serve/--stream), installed in
audio-features\.venv only. The measurement-only modes also run on the call-capture Python (read-only use).
"""
import argparse
import json
import os
import queue
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import numpy as np  # noqa: E402
import iris_audio_dsp as D  # noqa: E402

BLOCK_SECONDS = 0.25


def _resample(x, src, dst):
    if src == dst or len(x) == 0:
        return np.asarray(x, dtype=np.float64)
    n = int(len(x) * dst / src)
    return np.interp(np.linspace(0, len(x), n, endpoint=False), np.arange(len(x)), np.asarray(x, dtype=np.float64))


class Writer:
    def __init__(self, outdir, minutes):
        self.outdir = Path(outdir)
        self.outdir.mkdir(parents=True, exist_ok=True)
        self.minutes = minutes
        self.fh = None
        self.opened = 0.0

    def write(self, rec):
        now = time.time()
        if self.fh is None or now - self.opened >= self.minutes * 60:
            if self.fh:
                self.fh.close()
            name = "features-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".jsonl"
            self.fh = open(self.outdir / name, "a", encoding="utf-8")
            self.opened = now
        self.fh.write(json.dumps(D.public(rec), separators=(",", ":")) + "\n")
        self.fh.flush()

    def close(self):
        if self.fh:
            self.fh.close()
        self.fh = None


def probe():
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            print(i, d["name"], "|", sd.query_hostapis(d["hostapi"])["name"], "|", d.get("default_samplerate"))
    print("default input:", sd.default.device[0])


def open_mic(cb, device=None, block_seconds=None):
    import sounddevice as sd
    dev = sd.default.device[0] if device is None else device
    info = sd.query_devices(dev)
    host = sd.query_hostapis(info["hostapi"])["name"]
    rate = int(info.get("default_samplerate") or 48000)
    extra = None
    if "WASAPI" in host:
        try:
            extra = sd.WasapiSettings(exclusive=False, auto_convert=True)   # shared mode: never steals the mic
        except Exception:
            extra = None

    def _cb(indata, frames, t, st):
        cb(np.array(indata[:, 0] if indata.ndim > 1 else indata, dtype=np.float32), rate, time.time())

    kw = dict(samplerate=rate, channels=1, dtype="float32", device=dev, blocksize=int(rate * (block_seconds or BLOCK_SECONDS)), callback=_cb)
    if extra is not None:
        kw["extra_settings"] = extra
    return sd.InputStream(**kw), f"{info['name']} ({host})"


def check_guest(proc, w, flag, hub=None):
    """Apply the GUEST_HERE flag file: pause/resume the speech layer AND the compressed-audio stream (nothing is sent
    while it is on), and log the change as a 'mode' line. Ambient measurements continue."""
    here = Path(flag).exists()
    if hub is not None:
        hub.set_paused(here)
    if here != proc.speech_paused:
        proc.speech_paused = here
        w.write({"type": "mode", "t": time.time(), "guest_here": here,
                 "note": "speech layer paused" if here else "speech layer resumed"})
    return here


def start_tunnel(port):
    """A SECOND cloudflared quick tunnel for the doors port, using ..\\audio-pipe\\cloudflared.exe read-only.
    The running audio pipe and its tunnel are not touched."""
    import re
    import subprocess
    exe = HERE.parent / "audio-pipe" / "cloudflared.exe"
    if not exe.exists():
        raise SystemExit("cloudflared.exe not found in ..\\audio-pipe")
    lp = HERE / "cloudflared_doors.log"
    lf = open(lp, "w", encoding="utf-8")
    proc = subprocess.Popen([str(exe), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"], stdout=lf,
                            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(60):
        time.sleep(1)
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", lp.read_text(errors="ignore"))
        if m:
            return proc, m.group(0)
    return proc, None


def _status(msg):
    try:
        with open(HERE / "features_status.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg + "\n")
    except OSError:
        pass


def run(args):
    q = queue.Queue(maxsize=200)
    proc = D.Processor({"speech_enabled": bool(args.speech)})
    w = Writer(args.outdir, args.minutes_per_file)
    hub = enc = tun = url = token = None
    stop_doors = None
    if args.serve:
        import af_common
        import doors
        token = (HERE / "features_token.txt").read_text().strip()
        if len(token) < 32:
            raise SystemExit("features_token.txt missing or too short")
        hub = doors.Hub()
        _, stop_doors = doors.run_in_thread(args.outdir, token, hub, port=args.port, log=_status)
        _status(f"doors on 127.0.0.1:{args.port} (measurements{' + Opus audio' if args.stream else ''})")
        if args.stream:
            import audio_stream as AS
            enc = AS.OpusEncoder(bitrate=args.bitrate)
        if args.tunnel:
            import threading
            tstate = {"proc": None, "url": None}

            def keeper():
                # quick tunnels can be refused (e.g. HTTP 429 rate limit): retry with backoff 1, 2, 4 ... 10 min,
                # and restart it if cloudflared dies. Capture and measurements run regardless.
                back = 60
                while not (HERE / "STOP").exists():
                    p = tstate["proc"]
                    if p is None or p.poll() is not None:
                        tstate["url"] = None
                        p, u = start_tunnel(args.port)
                        tstate["proc"], tstate["url"] = p, u
                        _status("tunnel " + ("up" if u else f"not up (see cloudflared_doors.log); retry in {back} s"))
                        if not u:
                            try:
                                p.terminate()
                            except Exception:
                                pass
                            tstate["proc"] = None
                            for _ in range(back):
                                if (HERE / "STOP").exists():
                                    return
                                time.sleep(1)
                            back = min(600, back * 2)
                            continue
                        back = 60
                    time.sleep(2)
            threading.Thread(target=keeper, name="tunnel-keeper", daemon=True).start()
    check_guest(proc, w, HERE / "GUEST_HERE", hub)   # honour the flag from the very first frame

    def cb(x, rate, t):
        try:
            q.put_nowait((x, rate, t))
        except queue.Full:
            pass   # drop rather than block the audio thread

    stream, label = open_mic(cb, args.device, 0.02 if enc is not None else None)   # 20 ms blocks when streaming
    w.write({"type": "hello", "version": D.VERSION, "t": time.time(), "sr": D.SR, "speech_enabled": bool(args.speech),
             "device": label, "audio_stream": bool(enc), "note": "feature numbers only; no audio, no words, no identity"})
    stop = HERE / "STOP"
    guest = HERE / "GUEST_HERE"
    next_check = 0.0
    last_pub, kind = 0.0, "features-start"
    try:
        with stream:
            while not stop.exists():
                now = time.monotonic()
                if now >= next_check:   # 'Guest's here' flag file, checked about once a second
                    next_check = now + 1.0
                    check_guest(proc, w, guest, hub)
                    if args.serve and args.tunnel:
                        cur = tstate["url"]
                        if cur != url:
                            url, last_pub, kind = cur, 0.0, "features-start"
                            tun = tstate["proc"]
                    if url and not args.no_ntfy and time.time() - last_pub >= 240:
                        try:
                            af_common.publish(token, {"type": kind, "url": url})
                            kind, last_pub = "features-alive", time.time()
                        except Exception as e:
                            _status(f"ntfy publish failed: {type(e).__name__}")
                            last_pub = time.time() - 180
                try:
                    x, rate, t = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                y = _resample(x, rate, D.SR)
                del x
                t0 = t - len(y) / D.SR
                if enc is not None and not hub.paused:
                    for cap_t, pkt in enc.push(y, t0):   # Opus only; the PCM never leaves this process
                        hub.publish(cap_t, pkt)
                elif enc is not None:
                    enc.reset_clock()
                for rec in proc.push(y, t_start=t0):
                    w.write(rec)
                del y
    finally:
        for rec in proc.flush():
            w.write(rec)
        w.close()
        if url and not args.no_ntfy:
            try:
                af_common.publish(token, {"type": "features-stop"})
            except Exception:
                pass
        if stop_doors:
            stop_doors.set()
        if args.serve and args.tunnel and tstate.get("proc"):
            try:
                tstate["proc"].terminate()
            except Exception:
                pass


def _alive(pid):
    """True if a Windows process with this pid is still running (never signals it)."""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259     # STILL_ACTIVE
    except Exception:
        return False


class _Adopted:
    """A cloudflared started by an earlier run of this script (recorded in tunnel_adopt.json), kept across restarts so
    a restart does not have to ask trycloudflare.com for a new tunnel (they rate-limit with HTTP 429)."""

    def __init__(self, pid):
        self.pid = int(pid)

    def poll(self):
        return None if _alive(self.pid) else 1

    def terminate(self):
        import subprocess
        subprocess.run(["taskkill", "/PID", str(self.pid), "/F"], capture_output=True)


def run_raw(args):
    """Raw-send-only mode (Drayden's override, 12:31 AM MST Nov 25, call cab8967e): capture the mic, resample to
    16 kHz mono int16 and send it through the token-protected audio door. No measurements, no speech layer, no
    measurement door, nothing written to disk except the status/tunnel logs. 'Guest's here' (GUEST_HERE file) sends
    nothing at all while it is on (the box drops what it holds)."""
    import threading
    import af_common
    import doors
    token = (HERE / "features_token.txt").read_text().strip()
    if len(token) < 32:
        raise SystemExit("features_token.txt missing or too short")
    hub = doors.Hub(max_queue=250)          # 250 x 20 ms = 5 s per client, oldest dropped
    hub.hello_obj = {"codec": "pcm_s16le", "sr": D.SR, "channels": 1, "frame_ms": 20}
    _, stop_doors = doors.run_in_thread(None, token, hub, port=args.port, log=_status)
    _status(f"RAW mode: audio door on 127.0.0.1:{args.port} (int16 16 kHz mono PCM; no measurements)")
    stop, guest, adopt = HERE / "STOP", HERE / "GUEST_HERE", HERE / "tunnel_adopt.json"
    tstate = {"proc": None, "url": None}
    if args.tunnel:
        try:
            a = json.loads(adopt.read_text())
            if a.get("port") == args.port and a.get("url") and _alive(a["pid"]):
                tstate["proc"], tstate["url"] = _Adopted(a["pid"]), a["url"]
                _status(f"tunnel adopted (cloudflared pid {a['pid']})")
        except (OSError, ValueError, KeyError):
            pass

        def keeper():
            back = 60
            while not stop.exists():
                p = tstate["proc"]
                if p is None or p.poll() is not None:
                    tstate["url"] = None
                    p, u = start_tunnel(args.port)
                    tstate["proc"], tstate["url"] = p, u
                    _status("tunnel " + ("up" if u else f"not up (see cloudflared_doors.log); retry in {back} s"))
                    if u:
                        adopt.write_text(json.dumps({"pid": p.pid, "url": u, "port": args.port}))
                        back = 60
                    else:
                        try:
                            p.terminate()
                        except Exception:
                            pass
                        tstate["proc"] = None
                        for _ in range(back):
                            if stop.exists():
                                return
                            time.sleep(1)
                        back = min(600, back * 2)
                        continue
                time.sleep(2)
        threading.Thread(target=keeper, name="tunnel-keeper", daemon=True).start()
    hub.set_paused(guest.exists())
    q = queue.Queue(maxsize=500)

    def cb(x, rate, t):
        try:
            q.put_nowait((x, rate, t))
        except queue.Full:
            pass

    stream, label = open_mic(cb, args.device, 0.02)
    _status(f"RAW mode: mic {label}")
    url, last_pub, kind, next_check, last_stat = None, 0.0, "features-start", 0.0, time.time()
    try:
        with stream:
            while not stop.exists():
                now = time.monotonic()
                if now >= next_check:
                    next_check = now + 1.0
                    hub.set_paused(guest.exists())
                    if tstate["url"] != url:
                        url, last_pub, kind = tstate["url"], 0.0, "features-start"
                    if url and not args.no_ntfy and time.time() - last_pub >= 240:
                        try:
                            af_common.publish(token, {"type": kind, "url": url})
                            kind, last_pub = "features-alive", time.time()
                        except Exception as e:
                            _status(f"ntfy publish failed: {type(e).__name__}")
                            last_pub = time.time() - 180
                    if time.time() - last_stat >= 300:
                        last_stat = time.time()
                        _status(f"RAW sent {hub.sent_packets} packets / {hub.sent_bytes} bytes, clients {len(hub.clients)}, paused {hub.paused}")
                try:
                    x, rate, t = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if hub.paused:
                    continue                      # Guest's here: nothing is sent, nothing is kept
                y = _resample(x, rate, D.SR)
                pcm = (np.clip(y, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                hub.publish(t - len(y) / D.SR, pcm)
                del x, y, pcm
    finally:
        if url and not args.no_ntfy:
            try:
                af_common.publish(token, {"type": "features-stop"})
            except Exception:
                pass
        stop_doors.set()
        if tstate.get("proc") and not (HERE / "KEEP_TUNNEL").exists():
            try:
                tstate["proc"].terminate()
            except Exception:
                pass
            try:
                adopt.unlink()
            except OSError:
                pass


def selftest():
    rng = np.random.default_rng(0)
    n = 20 * D.SR
    t = np.arange(n) / D.SR
    x = rng.standard_normal(n) * 0.003
    f0 = 140 * np.exp(0.1 * np.sin(2 * np.pi * 0.5 * t))
    ph = 2 * np.pi * np.cumsum(f0) / D.SR
    amp = lambda k: (1 + 3 * np.exp(-((k * 140 - 600) / 150) ** 2) + 2 * np.exp(-((k * 140 - 1400) / 200) ** 2)) / k  # crude formants
    voiced = sum(amp(k) * np.sin(k * ph) for k in range(1, 20)) * (np.sin(2 * np.pi * 2.2 * t) > 0) * 0.03
    x[8 * D.SR:14 * D.SR] += voiced[8 * D.SR:14 * D.SR]
    p = D.Processor({"speech_enabled": True})
    outs = p.push(x) + p.flush()
    q = D.Processor({"speech_enabled": True})
    q.speech_paused = True
    paused = q.push(x) + q.flush()
    print(f"selftest guest_here: {sum(1 for o in paused if o['type'] == 'speech_segment')} speech segments while paused "
          f"(expected 0), {sum(1 for o in paused if o['type'] == 'ambient')} ambient blocks still emitted")
    if any(o["type"] == "speech_segment" for o in paused):
        return 1
    amb = [o for o in outs if o["type"] == "ambient"]
    seg = [o for o in outs if o["type"] == "speech_segment"]
    print(f"selftest: {len(amb)} ambient blocks, {len(seg)} speech segments, speech frames {p.stats['speech_frames']}/{p.stats['frames']}")
    print("largest line bytes:", max(len(json.dumps(D.public(o))) for o in outs))
    ok = bool(amb and seg)
    try:
        import av  # noqa: F401
        import websockets  # noqa: F401
    except ImportError:
        print("selftest stream: skipped (PyAV/websockets not in this Python; use the audio-features .venv)")
        return 0 if ok else 1
    return 0 if (ok and selftest_stream(x)) else 1


def selftest_stream(x):
    """Opus encode -> doors audio door on 127.0.0.1 (random port, no tunnel, no mic) -> local client -> decode."""
    import asyncio
    import secrets
    import threading
    import audio_stream as AS
    import doors
    from websockets.asyncio.client import connect
    token = secrets.token_hex(32)               # throwaway token for the loopback test only
    hub = doors.Hub()
    tmp = HERE / "outbox"
    tmp.mkdir(exist_ok=True)
    _, stop = doors.run_in_thread(tmp, token, hub, port=0)
    port = list(hub.server.sockets)[0].getsockname()[1]
    got = {"pk": 0, "bytes": 0, "lat": [], "paused_pk": 0}
    dec = AS.OpusDecoder()
    done = threading.Event()

    async def client():
        async with connect(f"ws://127.0.0.1:{port}/audio", additional_headers={"Authorization": "Bearer " + token}) as ws:
            t0 = None
            while not done.is_set():
                try:
                    m = await asyncio.wait_for(ws.recv(), 0.5)
                except asyncio.TimeoutError:
                    continue
                if isinstance(m, str):
                    j = json.loads(m)
                    if j.get("type") == "hello":
                        t0 = j["t0"]
                    continue
                seq, cap_ms, pl = AS.unpack(m)
                y = dec.decode(pl)
                got["pk"] += 1
                got["bytes"] += len(m)
                if hub.paused:
                    got["paused_pk"] += 1
                got["lat"].append((time.time() - (t0 + cap_ms / 1000 + len(y) / D.SR)) * 1000)
    th = threading.Thread(target=lambda: asyncio.run(client()), daemon=True)
    th.start()
    while not hub.clients:
        time.sleep(0.02)
    enc = AS.OpusEncoder(16000)
    c_enc, t_start, n = 0.0, time.time(), min(len(x) // 320, 400)   # 8 s, paced in real time
    for i in range(n):
        dt = t_start + (i + 1) * 0.02 - time.time()
        if dt > 0:
            time.sleep(dt)
        hub.set_paused(150 <= i < 250)          # 2 s of 'Guest's here' in the middle
        if hub.paused:
            enc.reset_clock()
            continue
        c0 = time.thread_time()
        for cap_t, pkt in enc.push(x[i * 320:(i + 1) * 320], time.time() - 0.02):
            hub.publish(cap_t, pkt)
        c_enc += time.thread_time() - c0
    time.sleep(0.3)
    done.set()
    th.join(2)
    stop.set()
    lat = sorted(got["lat"]) or [float("nan")]
    secs = (n - 100) * 0.02
    print(f"selftest stream: {got['pk']} Opus packets over loopback, {got['bytes'] / (secs * 30):.1f} bytes per 30 Hz beat "
          f"(incl. 8-byte header), latency p50 {lat[len(lat) // 2]:.1f} ms p95 {lat[int(len(lat) * 0.95)]:.1f} ms, "
          f"encode CPU {1000 * c_enc / secs:.1f} ms per s of audio, packets sent while GUEST pause on: {got['paused_pk']}")
    return got["pk"] > 250 and got["paused_pk"] == 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--speech", action="store_true", help="speech layer (prosody). Default OFF.")
    ap.add_argument("--device", type=int, default=None)
    ap.add_argument("--outdir", default=str(HERE / "outbox"))
    ap.add_argument("--minutes-per-file", type=float, default=5.0)
    ap.add_argument("--serve", action="store_true", help="doors server: measurement door (+ audio door with --stream)")
    ap.add_argument("--stream", action="store_true", help="Opus audio door (needs --serve; PyAV)")
    ap.add_argument("--bitrate", type=int, default=16000)
    ap.add_argument("--port", type=int, default=8768)
    ap.add_argument("--tunnel", action="store_true", help="own cloudflared quick tunnel for the doors port")
    ap.add_argument("--raw", action="store_true", help="RAW send-only: int16 16 kHz PCM through the audio door; no measurements (implies --serve)")
    ap.add_argument("--no-ntfy", action="store_true", help="do not post the sealed tunnel address to ntfy.sh")
    a = ap.parse_args()
    if a.probe:
        return probe()
    if a.selftest:
        return selftest()
    if a.raw:
        return run_raw(a)
    return run(a)


if __name__ == "__main__":
    sys.exit(main() or 0)
