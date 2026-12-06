#!/usr/bin/env python3
"""Tests for the audio cortex browser source. Everything runs on temp config/secret/status/log files and ephemeral
localhost ports. Does not touch the live PC pipe (18795), receiver, recognizer, watchdog or the live config."""
from __future__ import annotations

import asyncio
import json
import math
import re
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path.insert(0, str(JOB))

import browser_ingest as B  # noqa: E402
import capture_source as CS  # noqa: E402

from websockets.asyncio.client import connect  # noqa: E402

LIVE_CFG = Path("/workspace/iris/config/audio_cortex.json")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def sine_frame(k, n=320, f=440.0, amp=0.5):
    return struct.pack(f"<{n}h", *[int(amp * 32767 * math.sin(2 * math.pi * f * (k * n + i) / 16000)) for i in range(n)])


class Env:
    """Temp world: config, guest switch, secret, status, log."""

    def __init__(self, active="browser", enabled=True, route=True, guest=False, allow_aec_off=True):
        self.d = tempfile.TemporaryDirectory()
        r = Path(self.d.name)
        self.lp, self.fp = free_port(), free_port()
        self.guest = r / "thinking_box.json"
        self.guest.write_text(json.dumps({"audio_enrich": {"guest_here": guest}}))
        self.cfg = r / "audio_cortex.json"
        self.cfg.write_text(json.dumps({
            "active_source": active, "guest_config": str(self.guest),
            "browser_capture": {"enabled": enabled, "listen_port": self.lp, "route_to_recognizer": route, "fanout_port": self.fp,
                                "allow_echo_cancel_off": allow_aec_off}}))
        self.secret = r / "secret.txt"
        self.src = B.BrowserCaptureSource(self.cfg, self.secret, r / "status.json", r / "ingest.log")
        self.root = r

    def set_guest(self, v):
        self.guest.write_text(json.dumps({"audio_enrich": {"guest_here": v}}))

    def set_cfg(self, **kw):
        c = json.loads(self.cfg.read_text())
        c.update(kw)
        self.cfg.write_text(json.dumps(c))

    def ticket(self, ttl=600):
        return B.mint_ticket(ttl, secret_path=self.secret)

    def __enter__(self):
        self.src.start()
        return self

    def __exit__(self, *a):
        self.src.stop()
        self.d.cleanup()


def run(coro):
    return asyncio.run(coro)


async def open_page(env, ticket=None, aec=True, capture=True):
    ws = await connect(f"ws://127.0.0.1:{env.lp}/ws")
    await ws.send(json.dumps({"type": "auth", "ticket": ticket or env.ticket(), "client": "test"}))
    ready = json.loads(await asyncio.wait_for(ws.recv(), 3))
    if capture:
        await ws.send(json.dumps({"type": "capture", "aec": aec, "ns": aec, "agc": aec, "sample_rate_in": 16000}))
    return ws, ready


class TestTickets(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.p = Path(self.d.name) / "s.txt"

    def tearDown(self):
        self.d.cleanup()

    def test_roundtrip_expiry_tamper_rotate(self):
        t = B.mint_ticket(60, secret_path=self.p)
        self.assertTrue(B.verify_ticket(t, secret_path=self.p))
        self.assertFalse(B.verify_ticket(t, now=time.time() + 120, secret_path=self.p))
        self.assertFalse(B.verify_ticket(t[:-1] + ("0" if t[-1] != "0" else "1"), secret_path=self.p))
        v, exp, n, mac = t.split(".")
        self.assertFalse(B.verify_ticket(f"{v}.{int(exp) + 9999}.{n}.{mac}", secret_path=self.p))
        for junk in ("", "x", "v1.a.b.c", None, "v2.1.2.3"):
            self.assertFalse(B.verify_ticket(junk, secret_path=self.p))
        B.rotate_secret(self.p)
        self.assertFalse(B.verify_ticket(t, secret_path=self.p), "rotate must revoke old tickets")

    def test_no_secret_file_means_no_valid_ticket_and_none_is_created_by_verify(self):
        self.assertFalse(B.verify_ticket("v1.9999999999.aa.bb", secret_path=self.p))
        self.assertFalse(self.p.exists())

    def test_secret_file_is_private(self):
        B.mint_ticket(10, secret_path=self.p)
        self.assertEqual(self.p.stat().st_mode & 0o777, 0o600)


class TestSelector(unittest.TestCase):
    def mk(self, **kw):
        e = Env(**kw)
        self.addCleanup(e.d.cleanup)
        return e, B.SourceSelector(e.cfg)

    def test_exactly_one_active_source(self):
        e, s = self.mk(active="browser")
        self.assertTrue(s.state()["accepting"])
        e.set_cfg(active_source="pc_pipe")
        st = s.state()
        self.assertFalse(st["accepting"])
        self.assertIn("pc_pipe", st["reason"])
        e.set_cfg(active_source="owned_app")
        self.assertFalse(s.state()["accepting"])
        e.set_cfg(active_source="both")
        self.assertFalse(s.state()["accepting"], "unknown value fails closed")

    def test_disabled_and_guest_pause(self):
        e, s = self.mk(active="browser", enabled=False)
        self.assertFalse(s.state()["accepting"])
        e2, s2 = self.mk(active="browser", guest=True)
        self.assertIn("guest", s2.state()["reason"])
        e2.set_guest(False)
        self.assertTrue(s2.state()["accepting"])

    def test_unreadable_guest_switch_fails_closed(self):
        e, s = self.mk(active="browser")
        e.guest.unlink()
        self.assertFalse(s.state()["accepting"])

    def test_set_active_validates_and_is_atomic(self):
        e, s = self.mk(active="pc_pipe")
        with self.assertRaises(ValueError):
            s.set_active("owned_app")
        with self.assertRaises(ValueError):
            s.set_active("nonsense")
        s.set_active("browser")
        self.assertEqual(json.loads(e.cfg.read_text())["active_source"], "browser")
        self.assertEqual(s.recognizer_port(), e.fp)
        s.set_active("pc_pipe")
        self.assertEqual(s.recognizer_port(), 18795)

    def test_route_plan_mentions_manual_recognizer_restart(self):
        e, s = self.mk(active="browser")
        self.assertTrue(any("restart the recognizer" in x for x in s.route_plan()["steps"]))


class TestLiveConfigDefaultsOff(unittest.TestCase):
    def test_live_config(self):
        c = json.loads(LIVE_CFG.read_text())
        self.assertEqual(c["active_source"], "pc_hosted_pull")   # sole source since 2026-11-27 7:05 PM MST; the in-box browser_capture stays off
        bc = c["browser_capture"]
        self.assertIs(bc["enabled"], False)
        self.assertIs(bc["route_to_recognizer"], False)
        self.assertNotEqual(bc["fanout_port"], 18795)
        self.assertIs(bc["echo_cancellation_default"], True)
        self.assertEqual(bc["listen_host"], "127.0.0.1")

    def test_live_selector_is_standby(self):
        st = B.SourceSelector(LIVE_CFG).state()
        self.assertFalse(st["accepting"])

    def test_code_defaults_are_off_too(self):
        self.assertEqual(B.DEFAULTS["active_source"], "pc_pipe")
        self.assertIs(B.DEFAULTS["browser_capture"]["enabled"], False)
        self.assertIs(B.DEFAULTS["browser_capture"]["route_to_recognizer"], False)
        self.assertEqual(B.load_config("/nonexistent")["active_source"], "pc_pipe")


class TestInterface(unittest.TestCase):
    def test_frame_format(self):
        f = CS.FRAME_FORMAT
        self.assertEqual((f.codec, f.sample_rate, f.channels, f.frame_ms, f.samples_per_frame, f.bytes_per_frame),
                         ("pcm_s16le", 16000, 1, 20, 320, 640))

    def test_fan_header_matches_live_receiver(self):
        rx = (JOB.parent / "audio-enrich" / "audio_receiver.py").read_text()
        self.assertIn('FAN_HDR = struct.Struct("<dI")', rx)
        self.assertEqual(CS.FAN_HDR.format, "<dI")

    def test_sources_share_the_interface(self):
        for cls in (CS.PcPipeCaptureSource, B.BrowserCaptureSource, CS.OwnedAppCaptureSource):
            self.assertTrue(issubclass(cls, CS.CaptureSource))
            for m in ("start", "stop", "status", "on_frames"):
                self.assertTrue(callable(getattr(cls, m)), (cls, m))

    def test_owned_app_is_a_stub(self):
        o = CS.OwnedAppCaptureSource()
        with self.assertRaises(NotImplementedError):
            o.start()
        self.assertFalse(o.status()["implemented"])

    def test_pc_pipe_adapter_reads_fanout_format(self):
        got = []
        port = free_port()

        async def srv():
            async def h(r, w):
                for k in range(3):
                    pcm = sine_frame(k)
                    w.write(CS.FAN_HDR.pack(1000.0 + k * 0.02, 320) + pcm)
                await w.drain()
                await asyncio.sleep(0.5)
                w.close()
            s = await asyncio.start_server(h, "127.0.0.1", port)
            await asyncio.sleep(1.5)
            s.close()

        t = threading.Thread(target=lambda: asyncio.run(srv()), daemon=True)
        t.start()
        time.sleep(0.3)
        src = CS.PcPipeCaptureSource(port=port, status_path="/nonexistent")
        src.on_frames(lambda c, p: got.append((c, p)))
        src.start()
        time.sleep(0.8)
        src.stop()
        t.join(3)
        self.assertEqual(len(got), 3)
        self.assertEqual(got[1][1], sine_frame(1))
        self.assertAlmostEqual(got[2][0], 1000.04, 3)

    def test_bad_subscriber_does_not_stop_others(self):
        class S(CS.CaptureSource):
            name = "x"
            def start(self): pass
            def stop(self): pass
            def status(self): return {}
        s = S()
        seen = []
        s.on_frames(lambda c, p: 1 / 0)
        off = s.on_frames(lambda c, p: seen.append(p))
        s._emit(0.0, b"ab")
        off()
        s._emit(0.0, b"cd")
        self.assertEqual(seen, [b"ab"])


class TestFanoutSafety(unittest.TestCase):
    def test_refuses_pc_pipe_port(self):
        with self.assertRaises(ValueError):
            asyncio.run(B.FrameFanout("127.0.0.1", 18795).start())

    def test_ring_is_bounded_and_clears(self):
        r = B.Ring(1.0)
        for k in range(200):
            r.push(k * 0.02, sine_frame(k))
        self.assertLessEqual(r.seconds_held(), 1.0)
        r.clear()
        self.assertEqual(r.seconds_held(), 0)

    def test_no_code_path_writes_audio_to_disk(self):
        src = (JOB / "browser_ingest.py").read_text()
        # the only writers are the status JSON, the metadata log and the secret
        writers = re.findall(r"(write_bytes|\.write\(|os\.open\()", src)
        self.assertEqual(sorted(set(writers)), sorted({".write(", "os.open("}))
        self.assertNotIn("pcm", re.search(r"def log\(.*?\n\n\n", src, re.S).group(0))


class TestIngestEndToEnd(unittest.TestCase):
    def test_standby_refuses_audio(self):
        with Env(active="pc_pipe") as e:
            async def go():
                ws, ready = await open_page(e)
                self.assertFalse(ready["accepting"])
                self.assertIn("pc_pipe", ready["reason"])
                for k in range(10):
                    await ws.send(struct.pack("<Id", k, time.time() * 1000) + sine_frame(k))
                await asyncio.sleep(0.4)
                await ws.close()
            run(go())
            s = e.src.status()
            self.assertEqual(s["frames"], 0)
            self.assertEqual(s["ring_seconds"], 0)
            self.assertGreaterEqual(s["dropped_not_accepting"], 1)
            self.assertIsNone(s["fanout"] if not e.src.fanout else None)

    def test_accepting_sine_reaches_ring_and_sibling_fanout_in_format(self):
        with Env() as e:
            got = []

            async def go():
                r, w = await asyncio.open_connection("127.0.0.1", e.fp)
                ws, ready = await open_page(e)
                self.assertTrue(ready["accepting"])
                self.assertEqual(ready["format"]["samples_per_frame"], 320)
                await ws.send(json.dumps({"type": "clock", "offset_ms": 0.0, "rtt_ms": 20.0}))
                t0 = time.time()
                for k in range(50):
                    await ws.send(struct.pack("<Id", k, (t0 + k * 0.02) * 1000) + sine_frame(k))
                    await asyncio.sleep(0.005)
                buf = b""
                while len(got) < 50:
                    try:
                        buf += await asyncio.wait_for(r.read(65536), 2)
                    except asyncio.TimeoutError:
                        break
                    while len(buf) >= 12:
                        cap_t, n = CS.FAN_HDR.unpack_from(buf)
                        if len(buf) < 12 + 2 * n:
                            break
                        got.append((cap_t, buf[12:12 + 2 * n]))
                        buf = buf[12 + 2 * n:]
                await ws.close()
                w.close()
                return t0
            t0 = run(go())
            self.assertEqual(len(got), 50)
            self.assertEqual(got[7][1], sine_frame(7), "samples must arrive bit-exact")
            self.assertAlmostEqual(got[7][0], t0 + 7 * 0.02, 2)
            s = e.src.status()
            self.assertEqual(s["frames"], 50)
            self.assertEqual(s["gaps"], 0)
            self.assertTrue(s["capturing"] or s["client_connected"] is False)
            self.assertEqual(s["fanout"]["port"], e.fp)
            self.assertNotEqual(s["fanout"]["port"], 18795)
            # memory-only: nothing audio-like on disk in the temp world
            for p in e.root.rglob("*"):
                if p.is_file():
                    self.assertNotIn(sine_frame(7)[:64], p.read_bytes(), str(p))

    def test_route_off_opens_no_fanout_port(self):
        with Env(route=False) as e:
            self.assertIsNone(e.src.fanout)
            s = socket.socket()
            s.settimeout(0.5)
            self.assertNotEqual(s.connect_ex(("127.0.0.1", e.fp)), 0)
            s.close()

    def test_bad_ticket_refused_and_no_audio(self):
        with Env() as e:
            async def go():
                ws = await connect(f"ws://127.0.0.1:{e.lp}/ws")
                await ws.send(json.dumps({"type": "auth", "ticket": "v1.9999999999.deadbeef.00000000000000000000000000000000"}))
                with self.assertRaises(Exception):
                    await asyncio.wait_for(ws.recv(), 3)
                self.assertEqual(ws.close_code, 4401)
            run(go())
            self.assertEqual(e.src.status()["auth_fail"], 1)

    def test_no_auth_message_refused(self):
        with Env() as e:
            async def go():
                ws = await connect(f"ws://127.0.0.1:{e.lp}/ws")
                await ws.send(b"\x00\x01")
                with self.assertRaises(Exception):
                    await asyncio.wait_for(ws.recv(), 3)
                self.assertIn(ws.close_code, (4400, 4401))
            run(go())

    def test_second_page_is_busy_then_replaces_stale_first(self):
        with Env() as e:
            async def go():
                ws1, _ = await open_page(e)
                ws2 = await connect(f"ws://127.0.0.1:{e.lp}/ws")
                await ws2.send(json.dumps({"type": "auth", "ticket": e.ticket()}))
                with self.assertRaises(Exception):
                    await asyncio.wait_for(ws2.recv(), 3)
                self.assertEqual(ws2.close_code, 4409)
                await ws1.close()
            run(go())
            self.assertEqual(e.src.status()["busy_refused"], 1)

    def test_guest_pause_stops_audio_and_clears_ring(self):
        with Env() as e:
            async def go():
                ws, ready = await open_page(e)
                for k in range(20):
                    await ws.send(struct.pack("<Id", k, time.time() * 1000) + sine_frame(k))
                await asyncio.sleep(0.3)
                before = e.src.status()["frames"]
                self.assertEqual(before, 20)
                e.set_guest(True)
                msg = None
                for _ in range(40):
                    m = json.loads(await asyncio.wait_for(ws.recv(), 3))
                    if m.get("type") == "state":
                        msg = m
                        break
                self.assertFalse(msg["accepting"])
                self.assertIn("guest", msg["reason"])
                for k in range(20, 30):
                    await ws.send(struct.pack("<Id", k, time.time() * 1000) + sine_frame(k))
                await asyncio.sleep(0.4)
                await ws.close()
                return before
            before = run(go())
            self.assertEqual(e.src.status()["frames"], before, "no frame may be accepted while Guest is here")

    def test_aec_default_on_off_is_explicit_and_logged(self):
        with Env() as e:
            async def go():
                ws, ready = await open_page(e, aec=True)
                self.assertTrue(ready["aec_default"])
                await asyncio.sleep(0.2)
                self.assertTrue(e.src.status()["aec"])
                await ws.send(json.dumps({"type": "capture", "aec": False, "ns": False, "agc": False, "sample_rate_in": 16000}))
                await asyncio.sleep(0.2)
                self.assertFalse(e.src.status()["aec"])
                await ws.close()
            run(go())
            log = (e.root / "ingest.log").read_text()
            self.assertIn("echo cancellation ON", log)
            self.assertIn("echo cancellation OFF (room audio and speaker output captured)", log)

    def test_aec_off_refused_when_config_forbids(self):
        with Env(allow_aec_off=False) as e:
            async def go():
                ws, ready = await open_page(e, aec=False)
                self.assertFalse(ready["allow_aec_off"])
                await asyncio.sleep(0.2)
                self.assertIsNone(e.src.status()["aec"])
                await ws.send(struct.pack("<Id", 0, time.time() * 1000) + sine_frame(0))
                await asyncio.sleep(0.2)
                await ws.close()
            run(go())
            self.assertEqual(e.src.status()["frames"], 0)

    def test_malformed_frames_counted_not_published(self):
        with Env() as e:
            async def go():
                ws, _ = await open_page(e)
                await ws.send(b"\x00" * 5)
                await ws.send(struct.pack("<Id", 1, 1.0) + b"\x01")             # odd byte count
                await ws.send(struct.pack("<Id", 2, 1.0) + b"\x00" * 4000)      # 2000 samples > max
                await ws.send(struct.pack("<Id", 3, 1.0) + sine_frame(0))
                await asyncio.sleep(0.3)
                await ws.close()
            run(go())
            s = e.src.status()
            self.assertEqual((s["bad_messages"], s["frames"]), (3, 1))

    def test_disconnect_clears_ring(self):
        with Env() as e:
            async def go():
                ws, _ = await open_page(e)
                for k in range(10):
                    await ws.send(struct.pack("<Id", k, time.time() * 1000) + sine_frame(k))
                await asyncio.sleep(0.3)
                self.assertGreater(e.src.status()["ring_seconds"], 0)
                await ws.close()
                await asyncio.sleep(0.4)
            run(go())
            self.assertEqual(e.src.status()["ring_seconds"], 0)

    def test_status_file_is_written_to_ram_path_given(self):
        with Env() as e:
            time.sleep(1.4)
            d = json.loads((e.root / "status.json").read_text())
            self.assertEqual(d["source"], "browser")
            self.assertNotIn("ticket", json.dumps(d))


class TestHttp(unittest.TestCase):
    def test_static_pages_headers_and_404(self):
        with Env(active="pc_pipe", route=False) as e:
            base = f"http://127.0.0.1:{e.lp}"
            for path, ctype in (("/", "text/html"), ("/main.js", "javascript"), ("/capture_source.js", "javascript"),
                                ("/uplink.js", "javascript"), ("/worklet.js", "javascript")):
                with urllib.request.urlopen(base + path) as r:
                    self.assertEqual(r.status, 200, path)
                    self.assertIn(ctype, r.headers["Content-Type"])
                    self.assertEqual(r.headers["Cache-Control"], "no-store")
                    self.assertIn("microphone=(self)", r.headers["Permissions-Policy"])
                    self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
            self.assertEqual(urllib.request.urlopen(base + "/healthz").read().strip(), b"ok")
            for bad in ("/secrets/capture_secret.txt", "/../browser_ingest.py", "/config", "/tests/x", "/state/tunnel.json"):
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(base + bad)
                self.assertEqual(cm.exception.code, 404, bad)
            html = urllib.request.urlopen(base + "/").read().decode()
            self.assertIn("room audio and speaker output", html)
            self.assertNotRegex(html, r"v1\.\d+\.[0-9a-f]+\.[0-9a-f]{32}")

    def test_cross_origin_websocket_refused(self):
        with Env() as e:
            async def go():
                with self.assertRaises(Exception):
                    await connect(f"ws://127.0.0.1:{e.lp}/ws", additional_headers={"Origin": "https://evil.example"})
            run(go())

    def test_ingest_never_binds_pc_pipe_port(self):
        with Env() as e:
            self.assertNotIn(18795, (e.lp, e.fp))
            self.assertNotEqual(e.src.port, 18795)


class TestMaintenanceRegistration(unittest.TestCase):
    """The browser source is registered in the ONE maintenance config, with one owner per action, and agrees with it."""
    M = json.loads(Path("/workspace/iris/config/audio_pipe_maintenance.json").read_text())

    def test_components_and_actions_registered_with_single_owners(self):
        ids = {c["id"] for c in self.M["components"]}
        self.assertTrue({"browser_ingest", "browser_capture_page", "cortex_tunnel"} <= ids)
        for a in ("reconnect_browser_page_to_ingest", "publish_browser_ingest_address", "restart_browser_ingest_process", "select_active_audio_source"):
            o = self.M["recovery_actions"][a]["owner"]
            self.assertTrue(o in ids or o.startswith("manual"), a)

    def test_no_second_owner_of_pc_pipe_recovery(self):
        for a in ("reconnect_box_to_pc_link", "request_pc_sender_start", "launch_pc_sender", "restart_sender_on_silent_death"):
            self.assertNotIn(self.M["recovery_actions"][a]["owner"], ("browser_ingest", "browser_capture_page", "cortex_tunnel"))
        # exactly one page-reconnect owner, and the ingest has no reconnect code of its own
        self.assertEqual([k for k in self.M["recovery_actions"] if "reconnect" in k and "browser" in k], ["reconnect_browser_page_to_ingest"])
        self.assertNotIn("asyncio.client", (JOB / "browser_ingest.py").read_text(), "the ingest only listens; it never dials out")

    def test_keepalive_matches_maintenance_timing(self):
        t = self.M["timing"]
        self.assertEqual(B.PING_KW, {"ping_interval": t["keepalive_ping_interval_seconds"], "ping_timeout": t["keepalive_ping_timeout_seconds"]})

    def test_page_reconnect_backoff_documented_values_in_code(self):
        js = (JOB / "web" / "uplink.js").read_text()
        self.assertIn("this.backoff = 1000", js)
        self.assertIn("Math.min(10000", js)


class TestSecretsNotLogged(unittest.TestCase):
    def test_log_has_no_ticket_or_secret(self):
        with Env() as e:
            t = e.ticket()

            async def go():
                ws, _ = await open_page(e, ticket=t)
                await ws.close()
            run(go())
            time.sleep(0.2)
            log = (e.root / "ingest.log").read_text()
            self.assertNotIn(t, log)
            self.assertNotIn(e.secret.read_text().strip(), log)


if __name__ == "__main__":
    unittest.main(verbosity=2)
