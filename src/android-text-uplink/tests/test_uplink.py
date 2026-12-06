"""Tests for the text-only uplink. Localhost only; no network beyond 127.0.0.1; no third party.
Run: /usr/bin/python3 -m unittest discover -s tests -v   (from the android-text-uplink folder)
"""
from __future__ import annotations

import asyncio
import http.server
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "vendor"))
sys.path.insert(0, str(ROOT / "pc-staged"))
import textlink_common as tl  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402
from websockets.exceptions import InvalidStatus  # noqa: E402

PY = sys.executable


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_port(port, t=10):
    end = time.time() + t
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close(); return True
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"port {port} never opened")


def read_lines(out, sid):
    p = Path(out) / sid / "lines.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def wait_lines(out, sid, n, t=15):
    end = time.time() + t
    while time.time() < end:
        L = read_lines(out, sid)
        if len(L) >= n:
            return L
        time.sleep(0.05)
    return read_lines(out, sid)


def frame(sid, seq, text, kind="scripted"):
    return {"type": "text", "v": 1, "session": sid, "track": "Phone", "seq": seq,
            "sent_ms": tl.now_ms(), "text": text, "kind": kind}


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tl-test-"))
        self.out = self.tmp / "out"
        self.box_tok = secrets.token_hex(32); self.phone_tok = secrets.token_hex(32)
        for name, v in (("box", self.box_tok), ("phone", self.phone_tok)):
            p = self.tmp / name; p.write_text(v + "\n"); os.chmod(p, 0o600)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
                try: p.wait(5)
                except Exception: p.kill()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def spawn(self, args, name):
        lf = open(self.tmp / f"{name}.log", "a")
        p = subprocess.Popen([PY, "-u", *args], stdout=lf, stderr=subprocess.STDOUT, cwd=str(ROOT))
        lf.close()
        self.procs.append(p); return p

    def receiver_server(self):
        port = free_port()
        self.spawn([str(ROOT / "box/text_receiver.py"), "--port", str(port), "--token-file", str(self.tmp / "box"),
                    "--out", str(self.out), "--pid-file", str(self.tmp / "r.pid")], "recv")
        wait_port(port); return port

    def receiver_connect(self, url):
        return self.spawn([str(ROOT / "box/text_receiver.py"), "--connect", url, "--token-file", str(self.tmp / "box"),
                           "--out", str(self.out), "--pid-file", str(self.tmp / "rc.pid")], "recv-connect")

    def relay(self, port=None, announce=False):
        port = port or free_port()
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps({"port": port, "publish_url_via_ntfy": bool(announce)}))
        extra = ["--announce-url", f"ws://127.0.0.1:{port}"] if announce else []
        p = self.spawn([str(ROOT / "pc-staged/pc_relay.py"), "--token-file", str(self.tmp / "box"),
                        "--phone-token-file", str(self.tmp / "phone"), "--config", str(cfg),
                        "--run-dir", str(self.tmp / "relay-run"), *extra], "relay")
        wait_port(port); return port, p


async def phone_session(url, token, sid, frames, recv_until_ack=True, pre_pong=False):
    """Minimal raw phone client. Returns (welcome_last_seq, highest ack, pong_seen)."""
    acks, pong = [-1], [False]
    async with connect(url, additional_headers={"Authorization": "Bearer " + token}, open_timeout=5) as ws:
        await ws.send(json.dumps({"type": "hello", "session": sid, "device": "test"}))
        w = json.loads(await ws.recv())
        while w.get("type") != "welcome":
            w = json.loads(await ws.recv())
        if pre_pong:
            await ws.send(json.dumps({"type": "ping", "t0": tl.now_ms()}))
        for f in frames:
            await ws.send(f if isinstance(f, (bytes, str)) else json.dumps(f))
        want = max([f["seq"] for f in frames if isinstance(f, dict)] or [-1])
        end = time.time() + 5
        while time.time() < end and (acks[0] < want or (pre_pong and not pong[0])) and recv_until_ack:
            try:
                j = json.loads(await asyncio.wait_for(ws.recv(), 1))
            except asyncio.TimeoutError:
                continue
            if j["type"] == "ack": acks[0] = max(acks[0], j["seq"])
            elif j["type"] == "ping": await ws.send(json.dumps({"type": "pong", "t0": j["t0"], "t1": tl.now_ms()}))
            elif j["type"] == "pong": pong[0] = True
        return w["last_seq"]["Phone"], acks[0], pong[0]


class ReceiverTests(Env):
    def test_accepts_valid_token(self):
        port = self.receiver_server()
        ls, ack, _ = asyncio.run(phone_session(f"ws://127.0.0.1:{port}", self.box_tok, "s1", [frame("s1", 0, "hi")]))
        self.assertEqual(ls, -1); self.assertEqual(ack, 0)
        self.assertEqual([l["text"] for l in wait_lines(self.out, "s1", 1)], ["hi"])

    def test_rejects_bad_and_missing_token(self):
        port = self.receiver_server()
        for hdr in ({"Authorization": "Bearer " + "x" * 64}, {"Authorization": "Bearer " + self.phone_tok}, {}):
            async def go():
                async with connect(f"ws://127.0.0.1:{port}", additional_headers=hdr, open_timeout=5):
                    pass
            with self.assertRaises(InvalidStatus) as cm:
                asyncio.run(go())
            self.assertEqual(cm.exception.response.status_code, 401)
        self.assertFalse((self.out / "s1").exists())

    def test_dedupes_resends_by_sequence(self):
        port = self.receiver_server()
        url = f"ws://127.0.0.1:{port}"
        f = [frame("s2", i, f"line {i}") for i in range(5)]
        asyncio.run(phone_session(url, self.box_tok, "s2", f + [f[1], f[3]]))           # in-connection dups
        ls, ack, _ = asyncio.run(phone_session(url, self.box_tok, "s2", [frame("s2", i, f"line {i}") for i in range(8)]))
        self.assertEqual(ls, 4)                                                     # welcome tells sender where to resume
        self.assertEqual(ack, 7)
        L = wait_lines(self.out, "s2", 8)
        self.assertEqual([l["seq"] for l in L], list(range(8)))
        self.assertIn("dups=2", (self.out / "s2/frames.log").read_text())

    def test_ping_pong_and_clock_offset(self):
        port = self.receiver_server()
        ls, ack, pong = asyncio.run(phone_session(f"ws://127.0.0.1:{port}", self.box_tok, "s3", [], pre_pong=True))
        self.assertTrue(pong, "receiver answered our ping with a pong")
        # receiver pings immediately on connect; after our pong the offset must be set on the next line
        async def go():
            async with connect(f"ws://127.0.0.1:{port}", additional_headers={"Authorization": "Bearer " + self.box_tok}) as ws:
                await ws.send(json.dumps({"type": "hello", "session": "s3"}))
                got_ping = False
                end = time.time() + 6
                while time.time() < end and not got_ping:
                    j = json.loads(await ws.recv())
                    if j["type"] == "ping":
                        await ws.send(json.dumps({"type": "pong", "t0": j["t0"], "t1": tl.now_ms()})); got_ping = True
                await ws.send(json.dumps(frame("s3", 0, "after pong")))
                while json.loads(await ws.recv())["type"] != "ack":
                    pass
                return got_ping
        self.assertTrue(asyncio.run(go()))
        L = wait_lines(self.out, "s3", 1)
        self.assertIsNotNone(L[0]["clock_offset_ms"])
        self.assertLess(abs(L[0]["clock_offset_ms"]), 50)

    def test_lines_jsonl_shape_mst(self):
        port = self.receiver_server()
        asyncio.run(phone_session(f"ws://127.0.0.1:{port}", self.box_tok, "s4", [frame("s4", 0, "Shape check ✓", "typed")]))
        l = wait_lines(self.out, "s4", 1)[0]
        for k in ("track", "text", "kind", "session", "seq", "capture_start", "capture_end", "sent_at",
                  "relay_received_at", "received_at", "final_at", "sent_to_received_ms", "clock_offset_ms", "via", "source"):
            self.assertIn(k, l)
        for k in ("capture_start", "sent_at", "received_at", "final_at"):
            self.assertTrue(l[k].endswith("-07:00"), l[k])
        self.assertEqual((l["track"], l["text"], l["kind"], l["via"]), ("Phone", "Shape check ✓", "typed", "direct"))

    def test_text_only_refuses_binary_and_bad_frames(self):
        port = self.receiver_server()
        bad = [b"AP01" + b"\0" * 20, {"type": "text", "session": "s5", "track": "Phone", "seq": -1, "sent_ms": 1, "text": "x"},
               {"type": "text", "session": "s5", "track": "Phone", "seq": 0, "sent_ms": 1, "text": "y" * 5000},
               frame("s5", 0, "good")]
        asyncio.run(phone_session(f"ws://127.0.0.1:{port}", self.box_tok, "s5", bad))
        self.assertEqual([l["text"] for l in wait_lines(self.out, "s5", 1)], ["good"])
        time.sleep(0.3)
        self.assertEqual(len(read_lines(self.out, "s5")), 1)


class RelayTests(Env):
    def test_relay_token_split_and_paths(self):
        port, _ = self.relay()
        cases = [("/up", self.box_tok, 401), ("/up", "z" * 64, 401), ("/down", self.phone_tok, 401), ("/other", self.box_tok, 404)]
        for path, tok, code in cases:
            async def go():
                async with connect(f"ws://127.0.0.1:{port}{path}", additional_headers={"Authorization": "Bearer " + tok}, open_timeout=5):
                    pass
            with self.assertRaises(InvalidStatus) as cm:
                asyncio.run(go())
            self.assertEqual(cm.exception.response.status_code, code, path)

    def test_end_to_end_mock_sender_via_relay(self):
        port, _ = self.relay()
        self.receiver_connect(f"ws://127.0.0.1:{port}/down")
        lines = self.tmp / "script.txt"; lines.write_text("\n".join(f"mock line {i}" for i in range(20)))
        r = subprocess.run([PY, str(ROOT / "mock/mock_phone_sender.py"), "--url", f"ws://127.0.0.1:{port}/up",
                            "--token-file", str(self.tmp / "phone"), "--session", "e2e", "--lines", str(lines),
                            "--interval", "0.02", "--dup-every", "4", "--drop-after", "10", "--timeout", "30"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual((st["produced"], st["acked"]), (20, 19)); self.assertGreaterEqual(st["reconnects"], 1)
        L = wait_lines(self.out, "e2e", 20)
        self.assertEqual([l["seq"] for l in L], list(range(20)))
        self.assertTrue(all(l["via"] == "relay" and l["relay_received_at"].endswith("-07:00") for l in L))

    def test_offline_buffering_and_relay_restart_resend(self):
        port, relay = self.relay()
        url_up = f"ws://127.0.0.1:{port}/up"
        # phone sends while no box is connected: relay buffers
        asyncio.run(phone_session(url_up, self.phone_tok, "rs", [frame("rs", i, f"r{i}") for i in range(5)]))
        self.receiver_connect(f"ws://127.0.0.1:{port}/down")
        self.assertEqual(len(wait_lines(self.out, "rs", 5)), 5)
        # relay restarts (memory lost); phone's resend window replays 0..9; box keeps only new seqs
        relay.terminate(); relay.wait(5)
        self.relay(port)
        ls, ack, _ = asyncio.run(phone_session(url_up, self.phone_tok, "rs", [frame("rs", i, f"r{i}") for i in range(10)]))
        self.assertEqual(ls, -1); self.assertEqual(ack, 9)
        L = wait_lines(self.out, "rs", 10, t=20)
        self.assertEqual([l["seq"] for l in L], list(range(10)))
        time.sleep(0.5)
        self.assertEqual(len(read_lines(self.out, "rs")), 10)


class FakeNtfy(http.server.ThreadingHTTPServer):
    daemon_threads = True


class Handler(http.server.BaseHTTPRequestHandler):
    msgs: list = []
    def log_message(self, *a): pass
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        Handler.msgs.append({"id": str(len(Handler.msgs) + 1), "event": "message", "message": body,
                             "topic": self.path.strip("/")})
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    def do_GET(self):
        self.send_response(200); self.end_headers()
        if "poll=1" in self.path:                      # one-shot poll: return cached messages and close
            for m in list(Handler.msgs):
                if self.path.startswith("/" + m["topic"] + "/json"):
                    self.wfile.write((json.dumps(m) + "\n").encode())
            return
        sent = 0; end = time.time() + 2
        while time.time() < end:
            for m in Handler.msgs[sent:]:
                if self.path.startswith("/" + m["topic"] + "/json"):
                    self.wfile.write((json.dumps(m) + "\n").encode()); self.wfile.flush()
            sent = len(Handler.msgs); time.sleep(0.1)


class HandoffTests(Env):
    def test_sealed_announcement_rejects_foreign_token(self):
        sealed = tl.seal(self.box_tok, {"type": "start", "url": "wss://x", "session": "a", "t": time.time()})
        self.assertEqual(tl.unseal(self.box_tok, sealed)["url"], "wss://x")
        self.assertIsNone(tl.unseal(secrets.token_hex(32), sealed))
        self.assertNotEqual(tl.topic(self.box_tok), tl.topic(self.phone_tok))

    def test_watcher_launches_receiver_from_local_fake_ntfy(self):
        srv = FakeNtfy(("127.0.0.1", 0), Handler); threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        port, _ = self.relay()
        os.environ["TEXTLINK_NTFY_BASE"] = base
        try:
            # watcher uses box/token; run a copy of the box folder with the test token
            box = self.tmp / "boxcopy"; shutil.copytree(ROOT / "box", box, ignore=shutil.ignore_patterns("*.pid", "*.log", "token", "__pycache__"))
            (box / "token").write_text(self.box_tok); os.chmod(box / "token", 0o600)
            os.symlink(ROOT / "vendor", self.tmp / "vendor"); os.symlink(ROOT / "pc-staged", self.tmp / "pc-staged")
            env = dict(os.environ)
            lf = open(self.tmp / "watcher.log", "a")
            w = subprocess.Popen([PY, "-u", str(box / "text_watcher.py"), "--out", str(self.out), "--pid-file", str(self.tmp / "w-r.pid")],
                                 stdout=lf, stderr=subprocess.STDOUT, env=env, cwd=str(self.tmp))
            lf.close()
            self.procs.append(w)
            time.sleep(0.5)
            self.assertTrue(tl.publish(self.box_tok, {"type": "start", "url": f"ws://127.0.0.1:{port}/down", "session": "relay-test"}))
            asyncio.run(phone_session(f"ws://127.0.0.1:{port}/up", self.phone_tok, "ho", [frame("ho", 0, "via watcher")]))
            L = wait_lines(self.out, "ho", 1, t=20)
            self.assertEqual([l["text"] for l in L], ["via watcher"])
        finally:
            os.environ.pop("TEXTLINK_NTFY_BASE", None)
            (self.tmp / "boxcopy" / "WATCHER_OFF").touch()
            for p in self.procs:
                p.terminate()
            srv.shutdown()


class PhoneDiscoveryTests(Env):
    """Sealed ntfy hand-off for the phone (approved 2026-11-19). Local fake ntfy only; nothing leaves 127.0.0.1."""
    def setUp(self):
        super().setUp()
        self.srv = FakeNtfy(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        os.environ["TEXTLINK_NTFY_BASE"] = self.base

    def tearDown(self):
        os.environ.pop("TEXTLINK_NTFY_BASE", None)
        super().tearDown()
        self.srv.shutdown()

    def raw_topic(self, token):
        return [m["message"] for m in Handler.msgs if m["topic"] == tl.topic(token)]

    def wait_ann(self, token, n, t=10):
        end = time.time() + t
        while time.time() < end:
            a = tl.fetch_announcements(token)
            if len(a) >= n:
                return a
            time.sleep(0.1)
        return tl.fetch_announcements(token)

    def test_relay_publishes_both_sealed_messages_and_stops(self):
        port, relay = self.relay(announce=True)
        box = self.wait_ann(self.box_tok, 1); ph = self.wait_ann(self.phone_tok, 1)
        self.assertEqual(len(box), 1); self.assertEqual(len(ph), 1)
        self.assertEqual(box[0]["url"], f"ws://127.0.0.1:{port}/down")
        self.assertEqual(ph[0]["url"], f"ws://127.0.0.1:{port}/up")
        self.assertEqual(box[0]["session"], ph[0]["session"])
        self.assertNotEqual(tl.topic(self.box_tok), tl.topic(self.phone_tok))
        # nothing readable on the wire: no URL, port, session or token in either topic's raw payloads
        for raw in self.raw_topic(self.box_tok) + self.raw_topic(self.phone_tok):
            for needle in (str(port), "/up", "/down", "relay-", self.box_tok, self.phone_tok, "start"):
                self.assertNotIn(needle, raw)
        self.assertEqual(tl.current_start(ph)["url"], f"ws://127.0.0.1:{port}/up")
        (self.tmp / "relay-run" / "STOP").touch(); relay.wait(15)
        ph = self.wait_ann(self.phone_tok, 2); box = self.wait_ann(self.box_tok, 2)
        self.assertEqual([o["type"] for o in ph], ["start", "stop"])
        self.assertEqual([o["type"] for o in box], ["start", "stop"])
        self.assertIsNone(tl.current_start(ph), "a stopped relay is not offered to the phone")

    def test_wrong_token_cannot_unseal(self):
        self.relay(announce=True)
        self.wait_ann(self.phone_tok, 1)
        phone_raw = self.raw_topic(self.phone_tok); box_raw = self.raw_topic(self.box_tok)
        self.assertTrue(phone_raw and box_raw)
        stranger = secrets.token_hex(32)
        for raw in phone_raw:
            self.assertIsNone(tl.unseal(self.box_tok, raw, tl.PHONE_MAX_AGE_S))
            self.assertIsNone(tl.unseal(stranger, raw, tl.PHONE_MAX_AGE_S))
            tampered = raw[:30] + ("A" if raw[30] != "A" else "B") + raw[31:]
            self.assertIsNone(tl.unseal(self.phone_tok, tampered, tl.PHONE_MAX_AGE_S))
        for raw in box_raw:
            self.assertIsNone(tl.unseal(self.phone_tok, raw, tl.PHONE_MAX_AGE_S))
        self.assertEqual(tl.fetch_announcements(stranger), [])
        # a foreign token posting into the phone topic is ignored, not followed
        Handler.msgs.append({"id": "x", "event": "message", "topic": tl.topic(self.phone_tok),
                             "message": tl.seal(stranger, {"type": "start", "url": "wss://evil.example/up",
                                                           "session": "evil", "t": time.time() + 5})})
        self.assertNotEqual(tl.current_start(tl.fetch_announcements(self.phone_tok))["session"], "evil")

    def test_current_start_rules(self):
        t = time.time()
        a = [{"type": "start", "url": "wss://a/up", "session": "A", "t": t - 30},
             {"type": "start", "url": "wss://b/up", "session": "B", "t": t - 20}]
        self.assertEqual(tl.current_start(a)["session"], "B")
        self.assertEqual(tl.current_start(a + [{"type": "stop", "session": "B", "t": t - 10}])["session"], "A")
        self.assertIsNone(tl.current_start(a + [{"type": "stop", "session": "B", "t": t - 10},
                                                {"type": "stop", "session": "A", "t": t - 5}]))
        old = tl.seal(self.phone_tok, {"type": "start", "url": "wss://o/up", "session": "O", "t": t - 14 * 3600})
        self.assertIsNone(tl.unseal(self.phone_tok, old, tl.PHONE_MAX_AGE_S))
        mid = tl.seal(self.phone_tok, {"type": "start", "url": "wss://m/up", "session": "M", "t": t - 3600})
        self.assertIsNotNone(tl.unseal(self.phone_tok, mid, tl.PHONE_MAX_AGE_S))
        self.assertIsNone(tl.unseal(self.phone_tok, mid), "box watcher keeps the 5-minute freshness rule")

    def test_watcher_and_discovering_mock_end_to_end(self):
        # box watcher (copy with the test token) starts before the relay, like the real deploy
        box = self.tmp / "boxcopy"
        shutil.copytree(ROOT / "box", box, ignore=shutil.ignore_patterns("*.pid", "*.log", "*.out", "token", "__pycache__", "*.backup-*"))
        (box / "token").write_text(self.box_tok); os.chmod(box / "token", 0o600)
        os.symlink(ROOT / "vendor", self.tmp / "vendor"); os.symlink(ROOT / "pc-staged", self.tmp / "pc-staged")
        lf = open(self.tmp / "watcher.log", "a")
        w = subprocess.Popen([PY, "-u", str(box / "text_watcher.py"), "--out", str(self.out), "--pid-file", str(self.tmp / "w-r.pid")],
                             stdout=lf, stderr=subprocess.STDOUT, cwd=str(self.tmp))
        lf.close(); self.procs.append(w)
        time.sleep(0.5)
        port, relay = self.relay(announce=True)
        r = subprocess.run([PY, str(ROOT / "mock/mock_phone_sender.py"), "--discover", "--discover-poll", "1",
                            "--token-file", str(self.tmp / "phone"), "--session", "disc",
                            "--text", "one", "--text", "two", "--text", "three", "--text", "four", "--text", "five",
                            "--interval", "0.05", "--timeout", "30"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual((st["produced"], st["acked"], st["discoveries"]), (5, 4, 1))
        L = wait_lines(self.out, "disc", 5, t=20)
        self.assertEqual([l["text"] for l in L], ["one", "two", "three", "four", "five"])
        self.assertTrue(all(l["via"] == "relay" for l in L))
        self.assertIn("launched", (self.tmp / "watcher.log").read_text().replace("text receiver pid", "launched"))
        self.assertIn("box receiver connected", (self.tmp / "relay.log").read_text())
        (box / "WATCHER_OFF").touch()

    def test_mock_rediscovers_after_relay_restart(self):
        port1, relay1 = self.relay(announce=True)
        self.receiver_connect(f"ws://127.0.0.1:{port1}/down")
        p = subprocess.Popen([PY, "-u", str(ROOT / "mock/mock_phone_sender.py"), "--discover", "--discover-poll", "1",
                              "--rediscover-after", "2", "--token-file", str(self.tmp / "phone"), "--session", "redisc",
                              "--stdin", "--timeout", "40"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.procs.append(p)
        p.stdin.write("before restart\n"); p.stdin.flush()
        self.assertEqual(len(wait_lines(self.out, "redisc", 1)), 1)
        (self.tmp / "relay-run" / "STOP").touch(); relay1.wait(15)
        time.sleep(1.1)                                  # new relay session name (seconds resolution)
        port2, relay2 = self.relay(announce=True)        # new port = new "tunnel URL"
        self.receiver_connect(f"ws://127.0.0.1:{port2}/down")
        out, _ = p.communicate(input="after restart\n", timeout=45)
        st = json.loads(out.strip().splitlines()[-1])
        self.assertGreaterEqual(st["discoveries"], 2, out)
        L = wait_lines(self.out, "redisc", 2, t=20)
        self.assertEqual([l["text"] for l in L], ["before restart", "after restart"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
