"""Features sync (PC read-only server + box poller), tested locally with mocks. No tunnel, no ntfy, no network."""
import importlib.util
import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "pc")]
import af_common  # noqa: E402
import features_poller as FP  # noqa: E402

spec = importlib.util.spec_from_file_location("features_server", HERE / "pc" / "features_server.py")
FS = importlib.util.module_from_spec(spec)
spec.loader.exec_module(FS)
TOKEN = "a" * 64


def amb(i):
    return json.dumps({"type": "ambient", "t": 1000 + i, "dur": 1, "speech_frac": 0,
                       "ambient": {"rms_db": -50, "bands_db": [-53] * 8, "flux_max": 0.01}})


class TestSync(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.outbox = self.d / "outbox"
        self.outbox.mkdir()
        (self.d / "secret.wav").write_bytes(b"RIFF....")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), FS.make_handler(self.outbox, TOKEN))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.p = FP.Poller(TOKEN, self.d / "incoming", self.d / "poller_state.json")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def code(self, path, token=TOKEN, method="GET"):
        req = urllib.request.Request(self.base + path, method=method, headers={"Authorization": "Bearer " + token})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_auth_readonly_and_paths(self):
        (self.outbox / "features-20261124-235000.jsonl").write_text(amb(0) + "\n")
        (self.outbox / "notes.txt").write_text("x")
        self.assertEqual(self.code("/files", token="wrong"), 401)
        self.assertEqual(self.code("/files"), 200)
        self.assertEqual(self.code("/file/features-20261124-235000.jsonl"), 200)
        for bad in ("/file/../secret.wav", "/file/..%2Fsecret.wav", "/file/notes.txt", "/file/secret.wav", "/", "/outbox"):
            self.assertEqual(self.code(bad), 404, bad)
        self.assertEqual(self.code("/files", method="POST"), 405)
        self.assertEqual(self.code("/files", method="DELETE"), 405)
        files = json.loads(self.p._get(self.base, "/files"))["files"]
        self.assertEqual([f["name"] for f in files], ["features-20261124-235000.jsonl"])

    def test_poll_rounds_tail_partial_lines_and_filter(self):
        f = self.outbox / "features-20261124-235000.jsonl"
        lines = [amb(i) for i in range(10)]
        f.write_text("\n".join(lines[:5]) + "\n" + lines[5][:15])            # partial last line, as mid-write
        self.assertEqual(self.p.round(self.base), 5)
        with open(f, "a") as fh:
            fh.write(lines[5][15:] + "\n" + "\n".join(lines[6:]) + "\n")
            fh.write(json.dumps({"type": "audio", "samples": [0.1] * 50}) + "\n")   # never accepted
            fh.write(json.dumps({"type": "speech_segment", "duration_s": 1}) + "\n")
        p2 = FP.Poller(TOKEN, self.d / "incoming", self.d / "poller_state.json")   # offsets survive restart
        self.assertEqual(p2.round(self.base, speech_enabled=True, guest_here=True), 5)  # guest_here drops the segment
        got = (self.d / "incoming" / f.name).read_text().splitlines()
        self.assertEqual(len(got), 10)
        self.assertTrue(all(json.loads(g)["type"] == "ambient" for g in got))
        self.assertEqual(p2.st["counts"]["dropped"], 2)
        self.assertEqual(p2.round(self.base), 0)                            # nothing new

    def test_end_to_end_into_ingest(self):
        import ingest as I
        f = self.outbox / "features-20261124-235100.jsonl"
        f.write_text("\n".join(amb(i) for i in range(40)) + "\n")
        self.p.round(self.base)
        cfg = {"enabled": True, "speech_enabled": False, "guest_here": False, "incoming_dir": str(self.d / "incoming"),
               "state_path": str(self.d / "amb.json"), "weather": {}, "triage_base": 0.05, "triage_boost": 0.6,
               "triage_half_life_s": 90.0, "stale_seconds": 120.0}
        ing = I.Ingest(cfg)
        self.assertEqual(ing.scan(), 40)
        self.assertTrue(ing.w.summary().startswith("Room weather"))

    def test_freshness_30s(self):
        """A line written on the PC is on the box after the next round: worst case one poll interval (30 s)."""
        f = self.outbox / "features-20261124-235200.jsonl"
        f.write_text(amb(0) + "\n")
        self.p.round(self.base)
        with open(f, "a") as fh:
            fh.write(amb(1) + "\n")
        t0 = time.time()
        self.assertEqual(self.p.round(self.base), 1)
        self.assertLess(time.time() - t0, 2)


class TestHandoff(unittest.TestCase):
    def test_seal_roundtrip_own_topic(self):
        s = af_common.seal(TOKEN, {"type": "features-start", "url": "https://x.trycloudflare.com", "t": time.time()})
        self.assertEqual(af_common.unseal(TOKEN, s)["url"], "https://x.trycloudflare.com")
        self.assertIsNone(af_common.unseal("b" * 64, s))
        self.assertTrue(af_common.topic(TOKEN).startswith("iris-af-"))
        old = af_common.seal(TOKEN, {"type": "features-start", "url": "u", "t": time.time() - 3600})
        self.assertIsNone(af_common.unseal(TOKEN, old))

    def test_latest_url_mocked_ntfy(self):
        now = time.time()
        msgs = [{"event": "message", "message": af_common.seal(TOKEN, {"type": "features-start", "url": "https://a", "t": now - 100})},
                {"event": "message", "message": af_common.seal(TOKEN, {"type": "features-alive", "url": "https://b", "t": now - 10})},
                {"event": "message", "message": "garbage"},
                {"event": "message", "message": af_common.seal("c" * 64, {"type": "features-start", "url": "https://evil", "t": now})}]
        body = "\n".join(json.dumps(m) for m in msgs).encode()

        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        with mock.patch("urllib.request.urlopen", return_value=R(body)):
            self.assertEqual(af_common.latest_url(TOKEN), "https://b")
        stop = msgs + [{"event": "message", "message": af_common.seal(TOKEN, {"type": "features-stop", "t": now})}]
        with mock.patch("urllib.request.urlopen", return_value=R("\n".join(json.dumps(m) for m in stop).encode())):
            self.assertIsNone(af_common.latest_url(TOKEN))

    def test_poll_config_clamps(self):
        d = Path(tempfile.mkdtemp())
        c = d / "c.json"
        c.write_text(json.dumps({"audio_enrich": {"audio_enrich_enabled": True, "poll_seconds": 1}}))
        with mock.patch.object(FP.I, "CONFIG", c):
            cfg = FP.poll_cfg()
        self.assertEqual(cfg["poll_seconds"], 5.0)
        self.assertFalse(cfg["sync_enabled"])

    def test_server_source_is_read_only_and_audio_free(self):
        src = (HERE / "pc" / "features_server.py").read_text()
        for bad in (".wav", ".opus", "sounddevice", "open(p, \"w", "unlink", "rmtree"):
            self.assertNotIn(bad, src)
        self.assertIn('"127.0.0.1"', src)


if __name__ == "__main__":
    unittest.main()
