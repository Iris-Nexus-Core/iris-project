#!/usr/bin/env python3
"""Box-side beats (level / speech / pitch) derived from the PCM fan-out of the live source.

Built 2026-11-27 ~8:50 PM MST, call e478032b (Drayden's cleanup request). Replaces the beats the retired
audio_receiver.py used to write. Connects as one more localhost client of the pc_hosted_pull fan-out
(127.0.0.1:18800, the same one the recognizer reads), runs the same DSP, and publishes the same
/dev/shm/iris-audio/beats.json (30 Hz, last 3 s, tmpfs). Raw audio is never written to disk; only the
level/speech/f0 numbers leave this process. Pauses and clears when audio_enrich.guest_here is true.

  beats_from_fan.py run [--stop-file F] [--out-dir D] [--port N]
"""
import argparse, json, os, socket, struct, sys, time
from collections import deque
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "pc")]
import iris_audio_dsp as D  # noqa: E402

FAN_HDR = struct.Struct("<dI")
SR = 16000
BEAT_S = 1.0 / 30.0
CONFIG = Path(os.environ.get("THINKING_BOX_CONFIG") or HERE.parent.parent / "config" / "thinking_box.json")


def cfg():
    try:
        return json.loads(CONFIG.read_text()).get("audio_enrich", {})
    except Exception:
        return {}


class Ring:
    def __init__(self, seconds=30.0):
        self.n = int(seconds * SR); self.buf = np.zeros(self.n, np.float32); self.w = 0; self.t_end = None

    def write(self, x, t_start):
        k = len(x)
        if not k:
            return
        if self.t_end is not None and t_start - self.t_end > 0.03:
            pad = min(int((t_start - self.t_end) * SR), self.n)
            self.write(np.zeros(pad, np.float32), self.t_end)
        i = self.w % self.n; first = min(k, self.n - i)
        self.buf[i:i + first] = x[:first]
        if k > first:
            self.buf[:k - first] = x[first:]
        self.w += k; self.t_end = t_start + k / SR

    def span(self, t0, t1):
        if self.t_end is None:
            return np.zeros(0, np.float32)
        a = self.w - int(round((self.t_end - t0) * SR)); b = self.w - int(round((self.t_end - t1) * SR))
        a, b = max(a, self.w - self.n, 0), min(b, self.w)
        if b <= a:
            return np.zeros(0, np.float32)
        return self.buf[np.arange(a, b) % self.n]


def atomic(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj)); os.replace(tmp, path)


def recv_exact(s, n):
    b = bytearray()
    while len(b) < n:
        c = s.recv(n - len(b))
        if not c:
            raise ConnectionError("fan closed")
        b += c
    return bytes(b)


def run(port, out_dir, stop_file):
    out_dir.mkdir(parents=True, exist_ok=True)
    beats_path = out_dir / "beats.json"
    while not (stop_file and stop_file.exists()):
        try:
            s = socket.create_connection(("127.0.0.1", port), timeout=5); s.settimeout(5)
        except OSError:
            time.sleep(2); continue
        ring = Ring(5.0); frames = deque(maxlen=2000); beats = deque(maxlen=90); nxt = None
        proc = D.Processor({"speech_enabled": bool(cfg().get("speech_enabled", True))})
        proc.frame_cb = lambda t, sp, f: frames.append((t, bool(sp), f))
        last_cfg = 0.0; paused = False
        try:
            while not (stop_file and stop_file.exists()):
                if time.time() - last_cfg > 1.0:
                    last_cfg = time.time(); paused = bool(cfg().get("guest_here"))
                try:
                    cap_t, n = FAN_HDR.unpack(recv_exact(s, FAN_HDR.size))
                    pcm = recv_exact(s, n * 2)
                except socket.timeout:
                    continue
                if paused:
                    beats.clear(); nxt = None
                    atomic(beats_path, {"schema": "iris-audio-beats/1", "written": time.time(), "paused": True,
                                        "fields": ["t_capture", "level_dbfs", "speech", "f0_hz"], "beats": []})
                    continue
                x = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768.0
                ring.write(x, cap_t)
                for _ in proc.push(x.astype(np.float64), t_start=cap_t):
                    pass
                if nxt is None:
                    nxt = ring.t_end - BEAT_S
                made = False
                while nxt + BEAT_S <= ring.t_end:
                    a, b = nxt, nxt + BEAT_S
                    xs = ring.span(a, b)
                    lvl = float(10 * np.log10(np.mean(xs.astype(np.float64) ** 2) + 1e-12)) if len(xs) else None
                    fr = [f for f in frames if a - 0.016 <= f[0] < b]
                    f0s = [f[2] for f in fr if f[2] == f[2]]
                    beats.append([round(a, 3), None if lvl is None else round(lvl, 1), int(any(f[1] for f in fr)),
                                  round(float(np.median(f0s)), 1) if f0s else None])
                    nxt = b; made = True
                if made:
                    atomic(beats_path, {"schema": "iris-audio-beats/1", "written": time.time(), "paused": False,
                                        "fields": ["t_capture", "level_dbfs", "speech", "f0_hz"], "beats": list(beats)})
        except (ConnectionError, OSError):
            pass
        finally:
            try: s.close()
            except OSError: pass
        time.sleep(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["run"])
    ap.add_argument("--stop-file"); ap.add_argument("--out-dir", default="/dev/shm/iris-audio"); ap.add_argument("--port", type=int, default=18800)
    a = ap.parse_args()
    if a.port == 8790:
        sys.exit("refusing port 8790")
    run(a.port, Path(a.out_dir), Path(a.stop_file) if a.stop_file else None)
