"""Nuts-and-bolts tests for the PC text channel. Loopback only, test port 18892, temp dirs. Never touches 8790/8791,
18800/18801, words.jsonl, words_iris.jsonl or the live packet. Run with the audio-enrich venv (websockets 17.4)."""
import asyncio, json, os, sys, tempfile, time, unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="textchan-test-"))
os.environ["IRIS_TEXT_HOST_DIR"] = str(TMP / "host")
os.environ["IRIS_TEXT_SHM"] = str(TMP / "shm")
HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE)]
import text_channel as TC, pc_text_host as H, pc_text_pull as P, pc_text_send as S  # noqa: E402
import cortex_seal as SEAL  # noqa: E402

PORT = 18892
TOK = "test-features-token-not-real"


class T(unittest.TestCase):
    def test_ports_refused(self):
        for p in (8790, 8791, 18795, 18800, 18801):
            with self.assertRaises(SystemExit):
                TC.check_port(p)

    def test_ticket_scopes_separate(self):
        t = TC.mint_ticket(TOK)
        self.assertTrue(TC.verify_ticket(TOK, t))
        self.assertFalse(SEAL.verify_pull_ticket(TOK, t))            # text ticket cannot open the audio /pull
        self.assertFalse(TC.verify_ticket(TOK, SEAL.mint_pull_ticket(TOK)))   # audio pull ticket cannot open /text
        self.assertNotEqual(TC.topic(TOK), SEAL.topic(TOK))            # own sealed-address topic

    def test_pull_refuses_audio_word_logs(self):
        for n in ("words.jsonl", "words_iris.jsonl"):
            with self.assertRaises(SystemExit):
                P.TextPull(url="x", token=TOK, words_path=TMP / n)

    def test_end_to_end_loopback(self):
        asyncio.run(self._e2e())

    async def _e2e(self):
        from websockets.asyncio.client import connect
        host = H.TextHost(PORT, token=TOK, up="up-test")
        stop = TMP / "STOP"
        srv = asyncio.create_task(host.serve(stop_file=stop))
        await asyncio.sleep(0.3)
        words = TMP / "shm" / "words_pc.jsonl"
        pull = P.TextPull(url=f"http://127.0.0.1:{PORT}", token=TOK, words_path=words, status_path=TMP / "shm" / "st.json")
        pt = asyncio.create_task(pull.run(once_seconds=4))
        await asyncio.sleep(0.5)
        s = S.TextSender(PORT, token="up-test")
        await s.connect()
        now = time.time()
        ws = [{"word": "hello", "start": now - 0.6, "end": now - 0.4}, {"word": "Iris", "start": now - 0.3, "end": now - 0.1}]
        self.assertTrue(await s.send("partial", "hello", ws[:1]))
        self.assertTrue(await s.send("final", "hello Iris", ws))
        self.assertTrue(await s.send("final", "", []))
        # binary on /up is refused and closes that connection
        await s.ws.send(b"\x00\x01")
        await asyncio.sleep(0.2)
        self.assertEqual(s.ws.close_code, TC.CLOSE["binary"])
        # wrong up token, wrong ticket, audio pull ticket, binary-first on /text: all refused
        for path, first in (("/up", json.dumps({"type": "auth", "role": "up", "token": "nope"})),
                            ("/text", json.dumps({"type": "auth", "role": "text", "ticket": "t1.1.2.3"})),
                            ("/text", json.dumps({"type": "auth", "role": "text", "ticket": SEAL.mint_pull_ticket(TOK)})),
                            ("/text", b"\x00binary")):
            c = await connect(f"ws://127.0.0.1:{PORT}{path}")
            await c.send(first)
            try:
                await asyncio.wait_for(c.recv(), 2)
            except Exception:
                pass
            self.assertIn(c.close_code, (TC.CLOSE["unauthorized"], TC.CLOSE["binary"]))
        await pt
        stop.write_text("x")
        await asyncio.wait_for(srv, 3)
        recs = [json.loads(l) for l in words.read_text().splitlines()]
        real = [r for r in recs if not r.get("heartbeat")]
        self.assertEqual([r["kind"] for r in real], ["partial", "final", "final"])
        f = real[1]
        for k in ("kind", "box_unix_s", "text", "words"):
            self.assertIn(k, f)
        self.assertEqual(f["text"], "hello Iris")
        self.assertEqual(set(f["words"][0]), {"word", "start", "end", "lag_s"})
        self.assertEqual(f["source"], "pc_text")
        self.assertTrue(any(r.get("heartbeat") for r in recs))       # silence empties, like stream_box
        self.assertEqual(pull.after, 3)
        self.assertGreaterEqual(host.stats["refused"], 3)
        # duplicate after a resend is dropped
        self.assertFalse(pull.on_message(json.dumps(dict(real[1], type="words", v=1, seq=2))))
        with self.assertRaises(ConnectionAbortedError):
            pull.on_message(b"\x00")


if __name__ == "__main__":
    unittest.main(verbosity=1)
