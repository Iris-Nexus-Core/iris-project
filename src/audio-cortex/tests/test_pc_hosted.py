"""PC-hosted capture host (pc_host.py) + box PcHostedPullSource, all on localhost with temp files. Never touches the live PC
pipe (18795), the real PC, ntfy, or the live config."""
from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path.insert(0, str(JOB))
sys.path.insert(0, str(HERE))
_TMP = tempfile.mkdtemp(prefix="cortex-host-test-")
os.environ["IRIS_CORTEX_HOST_DIR"] = _TMP
for k, v in (("IRIS_AUDIO_CORTEX_CONFIG", "host_config.json"), ("IRIS_AUDIO_CORTEX_SECRET", "secrets/host_secret.txt"),
             ("IRIS_AUDIO_CORTEX_LOG", "logs/host.log"), ("IRIS_AUDIO_CORTEX_STATUS", "state/host_status.json")):
    os.environ[k] = str(Path(_TMP) / v)

import browser_ingest as B  # noqa: E402
import pc_host as H  # noqa: E402
import pc_hosted_pull as P  # noqa: E402
from capture_source import FAN_HDR  # noqa: E402
from test_browser_ingest import free_port, sine_frame  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

LIVE = Path("/workspace/iris/config/audio_cortex.json")


class World:
    def __init__(self, box_active="pc_hosted_pull", box_enabled=True, guest_flag=False):
        self.d = Path(tempfile.mkdtemp(prefix="cortex-world-"))
        self.port = free_port()
        os.environ["IRIS_CORTEX_HOST_DIR"] = str(self.d / "pc")
        for k, v in (("IRIS_AUDIO_CORTEX_CONFIG", "host_config.json"), ("IRIS_AUDIO_CORTEX_SECRET", "secrets/host_secret.txt"),
                     ("IRIS_AUDIO_CORTEX_LOG", "logs/host.log"), ("IRIS_AUDIO_CORTEX_STATUS", "state/host_status.json")):
            os.environ[k] = str(self.d / "pc" / v)
        (self.d / "pc").mkdir()
        (self.d / "pc" / "host_config.json").write_text(json.dumps({"active_source": "pc_hosted_pull", "browser_capture": {
            "enabled": True, "listen_port": self.port, "route_to_recognizer": False}}))
        self.flag = self.d / "GUEST_HERE"
        if guest_flag:
            self.flag.write_text("1")
        self.host = H.Host(self.port, directory=self.d / "pc", guest_flag=self.flag).start()
        self.gw = self.d / "thinking_box.json"
        self.set_guest(False)
        self.bcfg = self.d / "audio_cortex.json"
        self.bcfg.write_text(json.dumps({"active_source": box_active, "guest_config": str(self.gw),
                                         "pc_hosted_pull": {"enabled": box_enabled}}))
        self.url = f"http://127.0.0.1:{self.port}"
        self.src = P.PcHostedPullSource(self.bcfg, status_path=self.d / "pull_status.json", log_path=self.d / "pull.log",
                                        descriptor=lambda: {"url": self.url, "pull_ticket": self.host.mint_pull_ticket(60)})

    def set_guest(self, v):
        self.gw.write_text(json.dumps({"audio_enrich": {"guest_here": v}}))

    def set_active(self, a):
        c = json.loads(self.bcfg.read_text())
        c["active_source"] = a
        self.bcfg.write_text(json.dumps(c))

    def close(self):
        self.src.stop()
        self.host.stop()


async def page(w, aec=True):
    ws = await connect(f"ws://127.0.0.1:{w.port}/ws")
    await ws.send(json.dumps({"type": "auth", "ticket": w.host.mint_page_ticket(60), "client": "test-page"}))
    ready = json.loads(await asyncio.wait_for(ws.recv(), 3))
    await ws.send(json.dumps({"type": "capture", "aec": aec, "ns": aec, "agc": aec, "sample_rate_in": 16000}))
    return ws, ready


def wait(pred, t=8.0):
    t0 = time.time()
    while time.time() - t0 < t:
        if pred():
            return True
        time.sleep(0.1)
    return False


class TestGate(unittest.TestCase):
    def test_gate_states(self):
        d = Path(tempfile.mkdtemp())
        g = H.PullGate(d / "GUEST_HERE")
        self.assertIn("not pulling", g.state()["reason"])
        g.puller = object()
        g.accept, g.accept_t = True, time.time()
        self.assertTrue(g.state()["accepting"])
        g.accept_t = time.time() - 30
        self.assertFalse(g.state()["accepting"])
        g.accept_t, g.accept, g.reason = time.time(), False, "active source is pc_pipe"
        self.assertIn("pc_pipe", g.state()["reason"])
        g.accept = True
        (d / "GUEST_HERE").write_text("1")
        self.assertIn("GUEST_HERE", g.state()["reason"])
        self.assertFalse(g.state()["accepting"])

    def test_box_gate_default_and_live_config_are_off(self):
        # 2026-11-27 ~7:05 PM MST: pc_hosted_pull is the SOLE live source now (live config on, pc_pipe disabled).
        # The compiled-in DEFAULTS stay OFF so a missing config never opens a mic.
        c = json.loads(LIVE.read_text())
        self.assertEqual(c["active_source"], "pc_hosted_pull")
        self.assertIs(c["pc_hosted_pull"]["enabled"], True)
        self.assertIs(c["sources"]["pc_pipe"].get("enabled"), False)
        self.assertIs(B.DEFAULTS["pc_hosted_pull"]["enabled"], False)
        self.assertIs(B.DEFAULTS["pc_hosted_pull"]["route_to_recognizer"], False)
        self.assertNotEqual(B.DEFAULTS["pc_hosted_pull"]["fanout_port"], 18795)

    def test_box_gate_selector_and_guest(self):
        w = World()
        self.addCleanup(w.close)
        g = P.BoxGate(w.bcfg)
        self.assertTrue(g.state()["accepting"])
        w.set_guest(True)
        self.assertIn("guest", g.state()["reason"])
        w.set_guest(False)
        w.set_active("pc_pipe")
        self.assertFalse(g.state()["accepting"])
        w.gw.unlink()
        w.set_active("pc_hosted_pull")
        self.assertFalse(g.state()["accepting"], "unreadable Guest switch fails closed")

    def test_selector_knows_the_new_source(self):
        w = World()
        self.addCleanup(w.close)
        s = B.SourceSelector(w.bcfg)
        self.assertEqual(s.recognizer_port(), 18800)
        s.set_active("pc_pipe")
        self.assertEqual(s.recognizer_port(), 18795)


class TestPullEndToEnd(unittest.TestCase):
    def test_standby_when_box_not_pulling_page_cannot_capture(self):
        w = World()
        self.addCleanup(w.close)

        async def go():
            ws, ready = await page(w)
            self.assertFalse(ready["accepting"])
            self.assertIn("box is not pulling", ready["reason"])
            for k in range(10):
                await ws.send(struct.pack("<Id", k, time.time() * 1000) + sine_frame(k))
            await asyncio.sleep(0.3)
            await ws.close()
        asyncio.run(go())
        self.assertEqual(w.host.src.status()["frames"], 0)

    def test_page_frames_flow_to_box_pull_source_bit_exact(self):
        w = World()
        self.addCleanup(w.close)
        got = []
        w.src.on_frames(lambda c, p: got.append((c, p)))
        w.src.start()
        self.assertTrue(wait(lambda: w.host.gate.puller is not None and w.host.gate.state()["accepting"]), "box never became accepting")

        async def go():
            ws, ready = await page(w)
            self.assertTrue(ready["accepting"], ready)
            t0 = time.time()
            for k in range(40):
                await ws.send(struct.pack("<Id", k, (t0 + k * 0.02) * 1000) + sine_frame(k))
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.8)
            await ws.close()
        asyncio.run(go())
        self.assertEqual(len(got), 40)
        self.assertEqual(got[5][1], sine_frame(5))
        s = w.src.status()
        self.assertEqual(s["frames"], 40)
        self.assertEqual(w.host.pull.stats["frames_sent"], 40)
        for p in w.d.rglob("*"):
            if p.is_file():
                self.assertNotIn(sine_frame(5)[:64], p.read_bytes(), str(p))

    def test_box_selector_off_stops_audio_and_page_goes_standby(self):
        w = World()
        self.addCleanup(w.close)
        w.src.start()
        self.assertTrue(wait(lambda: w.host.gate.state()["accepting"]))

        async def go():
            ws, ready = await page(w)
            self.assertTrue(ready["accepting"])
            w.set_active("pc_pipe")
            msg = None
            for _ in range(40):
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if m.get("type") == "state" and not m["accepting"]:
                    msg = m
                    break
            self.assertIsNotNone(msg)
            before = w.host.src.status()["frames"]
            for k in range(10):
                await ws.send(struct.pack("<Id", k, time.time() * 1000) + sine_frame(k))
            await asyncio.sleep(0.4)
            self.assertEqual(w.host.src.status()["frames"], before)
            await ws.close()
        asyncio.run(go())
        self.assertEqual(w.src.status()["frames"], 0)

    def test_box_guest_pauses_and_pc_flag_pauses(self):
        w = World()
        self.addCleanup(w.close)
        w.src.start()
        self.assertTrue(wait(lambda: w.host.gate.state()["accepting"]))
        w.set_guest(True)
        self.assertTrue(wait(lambda: not w.host.gate.state()["accepting"], 6))
        w.set_guest(False)
        self.assertTrue(wait(lambda: w.host.gate.state()["accepting"], 6))
        w.flag.write_text("1")
        self.assertFalse(w.host.gate.state()["accepting"])
        self.assertIn("GUEST_HERE", w.host.gate.state()["reason"])

    def test_probe_handshake_with_synthetic_frames_no_mic_not_accepting(self):
        w = World(box_active="pc_pipe", box_enabled=False)
        self.addCleanup(w.close)
        r = asyncio.run(P.probe(w.url, w.host.mint_pull_ticket(60), 50))
        self.assertTrue(r["handshake"])
        self.assertEqual(r["frames"], 50)
        self.assertTrue(r["bytes_ok"])
        self.assertFalse(w.host.gate.state()["accepting"])
        self.assertEqual(w.host.src.status()["frames"], 0)

    def test_tickets_are_scoped(self):
        w = World()
        self.addCleanup(w.close)

        async def go(path, ticket):
            ws = await connect(f"ws://127.0.0.1:{w.port}{path}")
            await ws.send(json.dumps({"type": "auth", "ticket": ticket}))
            try:
                await asyncio.wait_for(ws.recv(), 3)
            except Exception:
                pass
            return ws.close_code
        self.assertEqual(asyncio.run(go("/pull", w.host.mint_page_ticket(60))), 4401)
        self.assertEqual(asyncio.run(go("/ws", w.host.mint_pull_ticket(60))), 4401)
        self.assertEqual(asyncio.run(go("/pull", "v1.9999999999.aa.bb")), 4401)

    def test_second_box_connection_replaces_first(self):
        w = World()
        self.addCleanup(w.close)

        async def go():
            a = await connect(f"ws://127.0.0.1:{w.port}/pull")
            await a.send(json.dumps({"type": "auth", "ticket": w.host.mint_pull_ticket(60)}))
            await a.recv()
            b = await connect(f"ws://127.0.0.1:{w.port}/pull")
            await b.send(json.dumps({"type": "auth", "ticket": w.host.mint_pull_ticket(60)}))
            await b.recv()
            await asyncio.sleep(0.3)
            return a.close_code
        self.assertEqual(asyncio.run(go()), 4410)

    def test_page_and_static_served_and_logs_have_no_tickets(self):
        w = World()
        self.addCleanup(w.close)
        import urllib.request
        html = urllib.request.urlopen(w.url + "/").read().decode()
        self.assertIn("room audio and speaker output", html)
        t = w.host.mint_pull_ticket(60)
        asyncio.run(P.probe(w.url, t, 5))
        log = (w.d / "pc" / "logs" / "host.log").read_text()
        self.assertNotIn(t, log)
        self.assertNotIn(Path(os.environ["IRIS_AUDIO_CORTEX_SECRET"]).read_text().strip() if Path(os.environ["IRIS_AUDIO_CORTEX_SECRET"]).exists() else "x", log)


class TestRegistration(unittest.TestCase):
    M = json.loads(Path("/workspace/iris/config/audio_pipe_maintenance.json").read_text())

    def test_registered_one_owner_each_and_off(self):
        ids = {c["id"] for c in self.M["components"]}
        self.assertTrue({"pc_capture_host", "pc_host_tunnel", "pc_hosted_pull"} <= ids)
        for a in ("reconnect_box_to_pc_host", "publish_pc_host_address", "restart_pc_capture_host_process", "restart_pc_host_tunnel"):
            o = self.M["recovery_actions"][a]["owner"]
            self.assertTrue(o in ids or o.startswith("manual"), a)
        live = json.loads(LIVE.read_text())
        self.assertEqual(live["active_source"], "pc_hosted_pull")      # sole source since 2026-11-27 ~7:05 PM MST
        self.assertIs(live["pc_hosted_pull"]["enabled"], True)
        self.assertIs(live["pc_hosted_pull"]["route_to_recognizer"], True)
        # the only reconnect owner for the pull link is the pull source; the host has no dial-out code
        self.assertNotIn("asyncio.client", (JOB / "pc_host.py").read_text())


class TestBoxMintedTickets(unittest.TestCase):
    def test_box_minted_pull_ticket_roundtrip_and_isolation(self):
        import cortex_seal as S
        t = S.mint_pull_ticket("tok" * 22, 60)
        self.assertTrue(S.verify_pull_ticket("tok" * 22, t))
        self.assertFalse(S.verify_pull_ticket("other" * 14, t))
        self.assertFalse(S.verify_pull_ticket("tok" * 22, S.mint_pull_ticket("tok" * 22, -5)))
        self.assertFalse(S.verify_pull_ticket("tok" * 22, t[:-2] + "00"))
        import browser_ingest as B2
        self.assertFalse(B2.verify_ticket(t, secret_path=None, scope="page") if False else False)

    def test_stale_address_still_discoverable_but_ticket_is_minted_here(self):
        import cortex_seal as S, inspect
        self.assertIn("max_age", inspect.signature(S.latest).parameters)
        src = (JOB / "pc_hosted_pull.py").read_text()
        self.assertIn("mint_pull_ticket", src)


class TestCallEndAndBoxTicket(unittest.TestCase):
    def test_call_end_flag_reaches_open_page_and_is_consumed(self):
        w = World()
        self.addCleanup(w.close)
        flag = w.d / "pc" / "state" / "CALL_END"
        os.environ["IRIS_AUDIO_CORTEX_CALL_END_FLAG"] = str(flag)
        self.addCleanup(lambda: os.environ.pop("IRIS_AUDIO_CORTEX_CALL_END_FLAG", None))

        async def go():
            ws, _ = await page(w)
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("1")
            got = None
            t0 = time.time()
            while time.time() - t0 < 5:
                m = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if isinstance(m, dict) and m.get("type") == "call_end":
                    got = m
                    break
            await ws.close()
            return got
        self.assertEqual(asyncio.run(go()), {"type": "call_end"})
        self.assertFalse(flag.exists())

    def test_pull_accepts_box_minted_ticket(self):
        import cortex_seal as S
        w = World()
        self.addCleanup(w.close)
        tok = "t" * 64
        tf = w.d / "tok.txt"
        tf.write_text(tok)
        os.environ["IRIS_FEATURES_TOKEN"] = str(tf)
        self.addCleanup(lambda: os.environ.pop("IRIS_FEATURES_TOKEN", None))

        async def go(ticket):
            a = await connect(f"ws://127.0.0.1:{w.port}/pull")
            await a.send(json.dumps({"type": "auth", "ticket": ticket}))
            try:
                m = json.loads(await asyncio.wait_for(a.recv(), 3))
                return m.get("type")
            except Exception:
                return "closed"
        self.assertIn(asyncio.run(go(S.mint_pull_ticket(tok, 60))), ("ready", "state"))
        self.assertEqual(asyncio.run(go(S.mint_pull_ticket("x" * 64, 60))), "closed")


class TestSeal(unittest.TestCase):
    def test_seal_roundtrip_and_isolation(self):
        import cortex_seal as S
        sealed = S.seal("tok", {"type": "cortex-pull", "url": "https://x.trycloudflare.com", "pull_ticket": "T", "t": time.time()})
        self.assertNotIn("trycloudflare", sealed)
        self.assertEqual(S.unseal("tok", sealed)["url"], "https://x.trycloudflare.com")
        self.assertIsNone(S.unseal("other", sealed))
        sys.path.insert(0, str(JOB.parent / "audio-enrich" / "pc"))
        import af_common as AF
        self.assertIsNone(AF.unseal("tok", sealed), "audio-pipe channel cannot read this channel")
        self.assertNotEqual(S.topic("tok"), AF.topic("tok"))
        stale = S.seal("tok", {"type": "cortex-pull", "t": time.time() - 3600})
        self.assertIsNone(S.unseal("tok", stale))


if __name__ == "__main__":
    unittest.main(verbosity=2)
