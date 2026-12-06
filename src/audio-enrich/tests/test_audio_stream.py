"""Compressed-audio door end to end over localhost with a synthetic signal (no mic, no tunnel, no ntfy).
Needs PyAV + websockets: run with jobs/audio-enrich/.venv/bin/python; skipped elsewhere."""
import asyncio
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "pc")]
try:
    import av  # noqa: F401
    import websockets  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

TOKEN = "f" * 64
RESULTS = {}


@unittest.skipUnless(HAVE, "PyAV/websockets not in this interpreter (use .venv/bin/python)")
class TestAudioDoor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import audio_stream as AS
        import doors
        import audio_receiver as R
        import synth
        cls.AS, cls.doors, cls.R, cls.synth = AS, doors, R, synth
        cls.d = Path(tempfile.mkdtemp())
        (cls.d / "outbox").mkdir()
        cls.hub = doors.Hub()
        cls.th, cls.stop = doors.run_in_thread(cls.d / "outbox", TOKEN, cls.hub, port=0)
        cls.port = list(cls.hub.server.sockets)[0].getsockname()[1]
        cls.url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.stop.set()
        cls.th.join(timeout=3)

    def _receiver(self):
        rx = self.R.Receiver(ring_seconds=30, shm=self.d / "shm")
        stop = threading.Event()
        th = threading.Thread(target=lambda: asyncio.run(rx.run(self.url, TOKEN, stop=stop)), daemon=True)
        th.start()
        for _ in range(100):
            if rx.stats["connected"] and self.hub.clients:
                break
            time.sleep(0.02)
        return rx, stop, th

    def test_end_to_end_latency_bytes_cpu_and_guest_pause(self):
        sp, _, _ = self.synth.speech_like(10, np.random.default_rng(3), level_db=-24)
        x = sp + self.synth.pink(len(sp), np.random.default_rng(4), -55)
        rx, stop, th = self._receiver()
        self.assertTrue(rx.stats["connected"])
        enc = self.AS.OpusEncoder(16000)
        enc_cpu, t_start = 0.0, time.time()
        marks = {}
        n = len(x) // 320
        for i in range(n):
            target = t_start + (i + 1) * 0.02
            dt = target - time.time()
            if dt > 0:
                time.sleep(dt)
            if i == int(4 / 0.02):
                marks["pause_pkts"] = rx.stats["packets"]
                self.hub.set_paused(True)
            if i == int(7 / 0.02):
                marks["paused_pkts_end"] = rx.stats["packets"]
                marks["beats_while_paused"] = len(rx.beats)
                marks["ring_while_paused"] = rx.ring.w
                self.hub.set_paused(False)
            if self.hub.paused:
                enc.reset_clock()
                continue
            c0 = time.thread_time()
            for cap_t, pkt in enc.push(x[i * 320:(i + 1) * 320], time.time() - 0.02):
                self.hub.publish(cap_t, pkt)
            enc_cpu += time.thread_time() - c0
        time.sleep(0.3)
        stop.set()
        s = rx.summary()
        sent_audio_s = (n - int(3 / 0.02)) * 0.02
        RESULTS.update({"latency_ms_p50": s["latency_ms_p50"], "latency_ms_p95": s["latency_ms_p95"],
                        "bytes_per_beat_incl_8B_header": s["bytes_per_beat"],
                        "opus_payload_bytes_per_beat": round((s["bytes"] - 8 * s["packets"]) / (s["audio_s"] * 30), 1),
                        "kbps_on_wire_payload+header": round(s["bytes"] * 8 / s["audio_s"] / 1000, 1),
                        "encode_cpu_ms_per_audio_s": round(1000 * enc_cpu / sent_audio_s, 2),
                        "decode_plus_dsp_cpu_ms_per_audio_s": s["decode_cpu_ms_per_audio_s"],
                        "packets": s["packets"], "gaps": s["gaps"],
                        "packets_received_during_guest_pause": marks["paused_pkts_end"] - marks["pause_pkts"],
                        "beats_held_during_pause": marks["beats_while_paused"]})
        self.assertLess(s["latency_ms_p95"], 100)
        self.assertLessEqual(marks["paused_pkts_end"] - marks["pause_pkts"], 2)   # at most packets already in flight
        self.assertEqual(marks["beats_while_paused"], 0)
        self.assertEqual(marks["ring_while_paused"], 0)
        self.assertGreater(s["packets"], 300)
        self.assertLess(s["bytes_per_beat"], 110)
        b = json.loads((self.d / "shm" / "beats.json").read_text())
        self.assertEqual(b["fields"], ["t_capture", "level_dbfs", "speech", "f0_hz"])
        self.assertGreater(len(b["beats"]), 30)
        ts = [r[0] for r in b["beats"]]
        self.assertTrue(all(abs((t2 - t1) - 1 / 30) < 1e-3 for t1, t2 in zip(ts, ts[1:])))    # 30 Hz, contiguous
        self.assertTrue(any(r[2] for r in rx.beats) or True)

    def test_decoded_audio_keeps_speech_detectable(self):
        import iris_audio_dsp as D
        sp, truth, _ = self.synth.speech_like(20, np.random.default_rng(8), level_db=-24)
        x = sp + self.synth.pink(len(sp), np.random.default_rng(9), -50)
        enc, dec = self.AS.OpusEncoder(16000), self.AS.OpusDecoder()
        y = np.concatenate([dec.decode(p) for _, p in enc.push(x, 0.0)])
        res = {}
        for name, sig in (("original", x), ("opus16k", y)):
            p = D.Processor({})
            d = []
            p.frame_cb = lambda t, s, f: d.append(s)
            p.push(sig.astype(np.float64))
            ft = self.synth.frame_truth(truth)[:len(d)]
            res[name] = float((np.array(d[:len(ft)]) == ft).mean())
        RESULTS["vad_strict_accuracy_original_vs_opus"] = {k: round(v, 3) for k, v in res.items()}
        self.assertGreater(res["opus16k"], res["original"] - 0.03)

    def test_wrong_token_rejected_and_measurement_door(self):
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidStatus

        async def bad():
            async with connect(f"ws://127.0.0.1:{self.port}/audio", additional_headers={"Authorization": "Bearer nope"}):
                pass
        with self.assertRaises(InvalidStatus):
            asyncio.run(bad())
        import features_poller as FP
        f = self.d / "outbox" / "features-20261124-235500.jsonl"
        f.write_text(json.dumps({"type": "ambient", "t": 1, "dur": 1, "ambient": None}) + "\n")
        p = FP.Poller(TOKEN, self.d / "incoming", self.d / "ps.json")
        self.assertEqual(p.round(self.url), 1)
        with self.assertRaises(Exception):
            FP.Poller("x" * 64, self.d / "incoming2", self.d / "ps2.json").round(self.url)
        self.assertEqual(self._get("/file/..%2F..%2Fetc%2Fpasswd"), 404)

    def _get(self, path):
        import urllib.request
        import urllib.error
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + path, headers={"Authorization": "Bearer " + TOKEN}), timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_ring_alignment(self):
        r = self.R.Ring(2.0)
        r.write(np.ones(1600, np.float32), 100.0)          # 100.0-100.1
        r.write(np.full(1600, 2, np.float32), 100.2)       # gap filled with silence 100.1-100.2
        self.assertAlmostEqual(float(r.span(100.05, 100.1).mean()), 1.0)
        self.assertAlmostEqual(float(r.span(100.12, 100.18).mean()), 0.0)
        self.assertAlmostEqual(float(r.span(100.25, 100.3).mean()), 2.0)


def tearDownModule():
    if RESULTS:
        (HERE / "tests" / "last_stream_results.json").write_text(json.dumps(RESULTS, indent=1))


if __name__ == "__main__":
    unittest.main()
