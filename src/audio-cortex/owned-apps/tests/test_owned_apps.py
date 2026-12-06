"""Tests for the owned-app capture stack (Windows client + box ingest), synthetic audio only.
No microphone, no speaker, no network beyond 127.0.0.1, nothing on the PC or a phone.
Run:  /workspace/iris/jobs/audio-enrich/.venv/bin/python -m unittest discover -s tests -v   (from owned-apps/)"""
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

OWNED = Path(__file__).resolve().parent.parent
CORTEX = OWNED.parent
sys.path[:0] = [str(OWNED / "windows"), str(OWNED / "box"), str(CORTEX)]

import browser_ingest as BI                       # noqa: E402  sibling, read-only
import owned_app_ingest as OI                     # noqa: E402
from iris_capture import wire                     # noqa: E402
from iris_capture.app import CaptureApp           # noqa: E402
from iris_capture.backends import SyntheticBackend  # noqa: E402
from iris_capture.framer import Framer, Resampler, to_mono, FRAME  # noqa: E402


def dominant_hz(pcm_list, sr=16000):
    x = np.frombuffer(b"".join(pcm_list), dtype="<i2").astype(np.float64)
    if len(x) < 1024:
        return None, 0.0
    sp = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / sr)
    return f[int(np.argmax(sp))], float(np.sqrt(np.mean(x ** 2)) / 32767)


def band_ratio(pcm_list, hz, sr=16000, width=30):
    x = np.frombuffer(b"".join(pcm_list), dtype="<i2").astype(np.float64)
    sp = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / sr)
    return float(sp[np.abs(f - hz) < width].sum() / sp.sum())


class Env:
    """Temp config/secret/guest files + a running OwnedAppIngest on an ephemeral port."""

    def __init__(self, active_source="owned_app", enabled=True, platform="windows", outbound=True, guest=False):
        self.tmp = Path(tempfile.mkdtemp(prefix="owned-app-test-"))
        self.guest_cfg = self.tmp / "thinking_box.json"
        self.set_guest(guest)
        self.cfg = self.tmp / "audio_cortex.json"
        self.write_cfg(active_source, enabled, platform, outbound)
        self.secret = self.tmp / "secret.txt"
        self.ticket = BI.mint_ticket(3600, secret_path=self.secret)
        self.ing = None

    def set_guest(self, on):
        self.guest_cfg.write_text(json.dumps({"audio_enrich": {"guest_here": bool(on)}}))

    def write_cfg(self, active_source, enabled, platform, outbound, extra=None):
        raw = {"active_source": active_source, "guest_config": str(self.guest_cfg),
               "browser_capture": {"enabled": active_source == "browser", "listen_port": 0},
               "owned_app_capture": {"enabled": enabled, "active_platform": platform, "listen_port": 0,
                                     "outbound_enabled": outbound}}
        raw.update(extra or {})
        self.cfg.write_text(json.dumps(raw))

    def start_ingest(self):
        self.ing = OI.OwnedAppIngest(config_path=self.cfg, secret_path=self.secret,
                                     status_path=self.tmp / "status.json", log_path=self.tmp / "ingest.log")
        self.frames = {}
        for p in OI.PLATFORMS:
            for s in OI.STREAMS:
                lst = self.frames[(p, s)] = []
                self.ing.source(p, s).on_frames(lambda t, pcm, lst=lst: lst.append((t, pcm)))
        self.ing.start()
        return f"http://127.0.0.1:{self.ing.port}"

    def stop(self):
        if self.ing:
            self.ing.shutdown()


def run_app(app, seconds, during=None):
    async def go():
        until = asyncio.Event()
        task = asyncio.ensure_future(app.run(until=until))
        t0 = time.time()
        while time.time() - t0 < seconds:
            if during:
                during(time.time() - t0)
            await asyncio.sleep(0.05)
        until.set()
        await task
    asyncio.run(go())


def synth_factory(freqs, calls):
    def f(stream, on_block, rate):
        calls.append(stream)
        return SyntheticBackend(on_block, rate=rate, freq=freqs[stream], amp=0.3, channels=2)
    return f


def app_cfg(url, ticket_path, **kw):
    c = {"ingest_url": url, "ticket_file": str(ticket_path), "outbound_enabled": True, "outbound_same_ingest": True,
         "guest_flag_paths": ["GUEST_HERE"], "capture_rate": 48000, "require_call_open": False}
    c.update(kw)
    return c


class TestFramer(unittest.TestCase):
    def _run(self, rate, block):
        r, f = Resampler(rate), Framer()
        t = np.arange(rate * 2) / rate
        x = np.stack([0.3 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
        out = []
        t0 = 1_700_000_000.0
        for i in range(0, len(x), block):
            out += f.push(r.process(to_mono(x[i:i + block])), t0 + i / rate)
        return out

    def test_48k_stereo_to_16k_frames(self):
        out = self._run(48000, 960)
        self.assertGreaterEqual(len(out), 98)
        self.assertTrue(all(len(p) == FRAME * 2 for _, p in out))
        dts = np.diff([t for t, _ in out])
        self.assertTrue(np.allclose(dts, 0.02, atol=1e-6))
        hz, rms = dominant_hz([p for _, p in out[5:]])
        self.assertAlmostEqual(hz, 440, delta=5)
        self.assertAlmostEqual(rms, 0.3 / np.sqrt(2), delta=0.02)
        self.assertGreater(band_ratio([p for _, p in out[5:]], 440), 0.99)   # no block-edge clicks

    def test_44k1_odd_blocks(self):
        out = self._run(44100, 441 * 2 + 7)
        hz, _ = dominant_hz([p for _, p in out[5:]])
        self.assertAlmostEqual(hz, 440, delta=5)
        self.assertGreater(band_ratio([p for _, p in out[5:]], 440), 0.98)

    def test_reanchor_after_stall(self):
        f = Framer()
        f.push(np.zeros(320, np.float32), 100.0)
        out = f.push(np.zeros(320, np.float32), 105.0)      # 5 s device stall
        self.assertAlmostEqual(out[0][0], 105.0, delta=0.001)


class TestWireMatchesSibling(unittest.TestCase):
    def test_header_identical(self):
        self.assertEqual(wire.HDR.format, BI.HDR.format)
        b = wire.pack_frame(7, 1234.5, b"\x01\x00" * 320)
        seq, c_ms = BI.HDR.unpack_from(b)
        self.assertEqual((seq, c_ms), (7, 1234500.0))

    def test_auth_and_capture_messages(self):
        a = json.loads(wire.auth("v1.x", "owned_app.windows", "outbound", "0.1.0"))
        self.assertEqual((a["type"], a["source"], a["stream"]), ("auth", "owned_app.windows", "outbound"))
        c = json.loads(wire.capture(48000))
        self.assertEqual((c["type"], c["aec"], c["sample_rate_in"]), ("capture", False, 48000))
        self.assertEqual(wire.ws_url("https://x.trycloudflare.com"), "wss://x.trycloudflare.com/ws")


class TestSelector(unittest.TestCase):
    def test_rules(self):
        e = Env()
        sel = OI.OwnedAppSelector(e.cfg)
        self.assertTrue(sel.state("owned_app.windows", "mic")["accepting"])
        self.assertTrue(sel.state("owned_app.windows", "outbound")["accepting"])
        self.assertFalse(sel.state("owned_app.android", "mic")["accepting"])
        self.assertFalse(sel.state("owned_app.ios", "mic")["accepting"])
        e.write_cfg("pc_pipe", True, "windows", True)
        self.assertIn("active source is pc_pipe", sel.state("owned_app.windows", "mic")["reason"])
        e.write_cfg("owned_app", False, "windows", True)
        self.assertIn("disabled", sel.state("owned_app.windows", "mic")["reason"])
        e.write_cfg("owned_app", True, "windows", False)
        self.assertTrue(sel.state("owned_app.windows", "mic")["accepting"])
        self.assertFalse(sel.state("owned_app.windows", "outbound")["accepting"])
        e.write_cfg("owned_app", True, "windows", True)
        e.set_guest(True)
        self.assertIn("guest_here", sel.state("owned_app.windows", "mic")["reason"])
        e.guest_cfg.unlink()
        self.assertFalse(sel.state("owned_app.windows", "mic")["accepting"])      # unreadable switch: fail closed

    def test_names(self):
        e = Env()
        ing = OI.OwnedAppIngest(config_path=e.cfg, secret_path=e.secret, status_path=e.tmp / "s.json")
        self.assertEqual(OI.OwnedAppCaptureSource.windows(ing).name, "owned_app.windows")
        self.assertEqual(OI.OwnedAppCaptureSource.android(ing, "outbound").name, "owned_app.android.outbound")
        self.assertIsInstance(ing.source("android"), BI.CaptureSource)


class TestEndToEnd(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.url = self.env.start_ingest()
        self.appdir = self.env.tmp / "app"
        self.appdir.mkdir()
        self.tk = self.appdir / "ingest_ticket.txt"
        self.tk.write_text(self.env.ticket)

    def tearDown(self):
        self.env.stop()

    def test_mic_and_outbound_separate_streams(self):
        calls = []
        app = CaptureApp(self.appdir, cfg=app_cfg(self.url, self.tk),
                         backend_factory=synth_factory({"mic": 440.0, "outbound": 880.0}, calls))
        run_app(app, 3.5)
        mic = [p for _, p in self.env.frames[("windows", "mic")]]
        out = [p for _, p in self.env.frames[("windows", "outbound")]]
        self.assertGreater(len(mic), 50)
        self.assertGreater(len(out), 50)
        self.assertTrue(all(len(p) == 640 for p in mic + out))
        self.assertAlmostEqual(dominant_hz(mic[5:])[0], 440, delta=5)
        self.assertAlmostEqual(dominant_hz(out[5:])[0], 880, delta=5)
        self.assertLess(band_ratio(mic[5:], 880), 0.001)          # outbound never mixed into mic
        self.assertLess(band_ratio(out[5:], 440), 0.001)
        self.assertEqual(self.env.frames[("android", "mic")], [])
        ts = [t for t, _ in self.env.frames[("windows", "mic")]]
        self.assertTrue(all(b > a for a, b in zip(ts, ts[1:])))
        self.assertLess(abs(ts[-1] - time.time()), 2.0)
        self.assertEqual(sorted(set(calls)), ["mic", "outbound"])

    def test_standby_never_opens_device(self):
        self.env.write_cfg("owned_app", True, "android", True)      # android is the active owned app
        calls = []
        app = CaptureApp(self.appdir, cfg=app_cfg(self.url, self.tk),
                         backend_factory=synth_factory({"mic": 440.0, "outbound": 880.0}, calls))
        run_app(app, 2.5)
        self.assertEqual(calls, [])
        self.assertEqual(self.env.frames[("windows", "mic")], [])
        self.assertEqual(app.state.get("mic"), "standby")

    def test_box_guest_switch_closes_devices(self):
        calls = []
        app = CaptureApp(self.appdir, cfg=app_cfg(self.url, self.tk),
                         backend_factory=synth_factory({"mic": 440.0, "outbound": 880.0}, calls))
        mark = {}

        def during(t):
            if t > 2.0 and "on" not in mark:
                self.env.set_guest(True)
                mark["on"] = len(self.env.frames[("windows", "mic")])
            if t > 4.5 and "after" not in mark:
                mark["after"] = len(self.env.frames[("windows", "mic")])
        run_app(app, 5.5, during)
        self.assertGreater(mark["on"], 10)
        self.assertEqual(app.backends, {})                          # devices closed
        self.assertEqual(app.state.get("mic"), "standby")
        late = len(self.env.frames[("windows", "mic")]) - mark["after"]
        self.assertEqual(late, 0)

    def test_local_guest_flag(self):
        (self.appdir / "GUEST_HERE").write_text("")
        calls = []
        app = CaptureApp(self.appdir, cfg=app_cfg(self.url, self.tk),
                         backend_factory=synth_factory({"mic": 440.0, "outbound": 880.0}, calls))
        run_app(app, 2.5)
        self.assertEqual(calls, [])
        self.assertEqual(app.state.get("mic"), "paused")

    def test_call_open_hook(self):
        calls = []
        app = CaptureApp(self.appdir, cfg=app_cfg(self.url, self.tk, require_call_open=True),
                         backend_factory=synth_factory({"mic": 440.0, "outbound": 880.0}, calls))
        seen = {}

        def during(t):
            if t > 2.0 and "open" not in seen:
                seen["before"] = (list(calls), app.state.get("mic"))
                (self.appdir / "CALL_OPEN").write_text("x")          # what `iris_capture_app.py call-open` writes
                seen["open"] = True
        run_app(app, 4.0, during)
        self.assertEqual(seen["before"], ([], "idle"))
        self.assertIn("mic", calls)
        self.assertGreater(len(self.env.frames[("windows", "mic")]), 20)

    def test_bad_ticket_is_fatal_no_reconnect(self):
        self.tk.write_text("v1.9999999999.00.deadbeef")
        app = CaptureApp(self.appdir, cfg=app_cfg(self.url, self.tk, outbound_enabled=False),
                         backend_factory=synth_factory({"mic": 440.0}, []))
        run_app(app, 3.0)
        self.assertEqual(app.fatal.get("mic"), "unauthorized")
        self.assertEqual(self.env.ing.stats["auth_fail"], 1)

    def test_nothing_audio_on_disk(self):
        app = CaptureApp(self.appdir, cfg=app_cfg(self.url, self.tk),
                         backend_factory=synth_factory({"mic": 440.0, "outbound": 880.0}, []))
        run_app(app, 2.5)
        names = sorted(p.name for p in self.appdir.iterdir())
        self.assertEqual(names, ["ingest_ticket.txt", "iris_capture.log", "status.json"])
        for p in self.appdir.iterdir():
            p.read_text(encoding="utf-8")                            # text only
            self.assertLess(p.stat().st_size, 20000)
        self.assertNotIn(self.env.ticket, (self.appdir / "iris_capture.log").read_text())


class TestCompatWithSiblingBrowserIngest(unittest.TestCase):
    """The owned app's mic link speaks protocol v1 exactly: the UNMODIFIED sibling BrowserCaptureSource accepts it."""

    def test_sibling_ingest_accepts_app(self):
        e = Env(active_source="browser")
        src = BI.BrowserCaptureSource(config_path=e.cfg, secret_path=e.secret, status_path=e.tmp / "b.json",
                                      log_path=e.tmp / "b.log")
        got = []
        src.on_frames(lambda t, p: got.append(p))
        src.start()
        try:
            appdir = e.tmp / "app"
            appdir.mkdir()
            (appdir / "t.txt").write_text(e.ticket)
            app = CaptureApp(appdir, cfg=app_cfg(f"http://127.0.0.1:{src.port}", appdir / "t.txt",
                                                 outbound_enabled=False),
                             backend_factory=synth_factory({"mic": 440.0}, []))
            run_app(app, 3.0)
        finally:
            src.stop()
        self.assertGreater(len(got), 50)
        self.assertAlmostEqual(dominant_hz(got[5:])[0], 440, delta=5)



class FakeWS:
    """Minimal websocket double: replies 'ready accepting', records everything the app sends."""

    def __init__(self):
        self.sent = []
        self.q = asyncio.Queue()
        self.q.put_nowait(json.dumps({"type": "ready", "accepting": True, "reason": "active", "call_open": True}))

    async def send(self, m):
        self.sent.append(m)

    async def close(self):
        pass

    def __aiter__(self):
        async def gen():
            while True:
                yield await self.q.get()
        return gen()


class TestEchoCancelWiring(unittest.TestCase):
    """echo_cancel on: mic -> AecStage -> framer, reference = the loopback stream; aec reported truthfully."""

    def _run(self, seconds=4.0, **cfg_kw):
        tmp = Path(tempfile.mkdtemp(prefix="aec-test-"))
        (tmp / "ingest_ticket.txt").write_text("v1.fake")
        conns = {}

        async def connect(url):
            ws = FakeWS()
            conns.setdefault(len(conns), ws)
            return ws
        cfg = app_cfg("http://127.0.0.1:1", tmp / "ingest_ticket.txt", **cfg_kw)
        app = CaptureApp(tmp, cfg=cfg, connect=connect,
                         backend_factory=synth_factory({"mic": 440.0, "outbound": 880.0}, []))
        run_app(app, seconds)
        by = {}
        for i, ws in conns.items():
            auth = json.loads(ws.sent[0])
            by[auth["stream"]] = ws
        return app, by

    @staticmethod
    def captures(ws):
        return [m for m in (wire.parse(x) for x in ws.sent if isinstance(x, str)) if m and m["type"] == "capture"]

    @staticmethod
    def frames(ws):
        return [wire.unpack_frame(x) for x in ws.sent if isinstance(x, (bytes, bytearray))]

    def test_default_off_reports_aec_false(self):
        app, by = self._run(2.5)
        self.assertIsNone(app.pipes["mic"].aec)
        self.assertEqual([c["aec"] for c in self.captures(by["mic"])], [False])

    def test_on_reports_true_and_keeps_format_and_timing(self):
        app, by = self._run(4.0, echo_cancel=True)
        self.assertIsNotNone(app.pipes["mic"].aec)
        self.assertEqual([c["aec"] for c in self.captures(by["mic"])], [True])
        self.assertEqual([c["aec"] for c in self.captures(by["outbound"])], [False])      # loopback itself is never cancelled
        fr = self.frames(by["mic"])
        self.assertGreater(len(fr), 80)
        self.assertTrue(all(len(p) == 640 for _, _, p in fr))
        self.assertEqual([s for s, _, _ in fr], list(range(len(fr))))                      # seq contiguous
        cap = np.array([c for _, c, _ in fr]) / 1000.0
        self.assertTrue(np.allclose(np.diff(cap), 0.02, atol=0.0015))                      # 20 ms spacing intact
        self.assertIn("aec", app.status()["streams"]["mic"])
        self.assertTrue(any("echo_cancel ON" in e for e in app.events))

    def test_canceller_error_passes_mic_through_and_reports_false(self):
        from iris_capture import echo_cancel as EC
        orig = EC.EchoCanceller.process

        def boom(self, mic, ref):
            raise ValueError("synthetic failure")
        EC.EchoCanceller.process = boom
        try:
            app, by = self._run(4.0, echo_cancel=True)
        finally:
            EC.EchoCanceller.process = orig
        caps = [c["aec"] for c in self.captures(by["mic"])]
        self.assertEqual(caps[-1], False)                                                   # never claims aec after a failure
        self.assertNotIn(True, caps[caps.index(False):] if False in caps else caps)
        fr = self.frames(by["mic"])
        self.assertGreater(len(fr), 50)                                                     # mic never lost
        hz, _ = dominant_hz([p for _, _, p in fr[15:]])
        self.assertAlmostEqual(hz, 440, delta=8)
        self.assertTrue(any("echo cancel error" in e for e in app.events))

    def test_needs_loopback_else_stays_off(self):
        app, by = self._run(2.0, echo_cancel=True, outbound_enabled=False, outbound_same_ingest=False)
        self.assertIsNone(app.pipes["mic"].aec)
        self.assertEqual([c["aec"] for c in self.captures(by["mic"])], [False])
        self.assertTrue(any("needs both" in e for e in app.events))

if __name__ == "__main__":
    unittest.main()
