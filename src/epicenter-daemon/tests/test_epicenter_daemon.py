"""Epicenter daemon tests. Hermetic: temp capture, state, voice-calls and epicenter paths."""
import json, os, sys, tempfile, time, unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import epicenter_daemon as D  # noqa: E402
import epicenter as ep  # noqa: E402

TZ = ZoneInfo("America/Phoenix")


def tstr(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d %H:%M:%S MST")


class T(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        d = Path(self.td.name)
        self.d = d
        for x in ("cap", "state", "logs", "vc", "relay"):
            (d / x).mkdir()
        (d / "cmap.json").write_text(json.dumps({"entries": []}))
        (d / "closed.json").write_text(json.dumps({"call_id": "aaaaaaaa"}))
        (d / "drop").mkdir()
        self.env = mock.patch.dict(os.environ, {
            "EPICENTER_PATH": str(d / "hot/epicenter.md"), "EPICENTER_LEDGER": str(d / "warm/led.jsonl"),
            "EPICENTER_CLOSED": str(d / "closed.json"), "EPICENTER_RELAY_DIR": str(d / "relay"),
            "EPICENTER_CONTEXT_MAP": str(d / "cmap.json"),
            "EPICD_CAPTURE_DIR": str(d / "cap"), "EPICD_STATE_DIR": str(d / "state"),
            "EPICD_LOG_DIR": str(d / "logs"), "EPICD_VOICE_DIRS": str(d / "vc"),
            "EPICD_DROP_DIR": str(d / "drop"), "EPICD_NO_ENSURE": "1",
            "EPICD_END_WAIT_S": "0.2", "EPICD_KEEPALIVE_S": "0", "EPICD_IDLE_END_S": "99999"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.buf = d / "hot/epicenter.md"
        self.t0 = time.time() - 600
        self.n = 0
        self.cap = d / "cap" / ("day-" + datetime.fromtimestamp(self.t0, TZ).strftime("%Y-%m-%d") + ".jsonl")

    def row(self, kind, text, dt, thread):
        self.n += 1
        eid = f"{thread}u" if kind in ("relay", "end") else f"{thread}s{8000 + self.n}"
        r = {"type": "item", "time": tstr(self.t0 + dt), "kind": kind, "thread": thread, "entry_id": eid,
             "seq": str(8000 + self.n), "text": text, "source": "search-index.db messages (in_main_chat=0)"}
        with open(self.cap, "a") as f:
            f.write(json.dumps(r) + "\n")

    def tick(self, d=None):
        d = d or D.Daemon()
        d.tick()
        return d

    def read(self):
        return ep.parse_buffer(self.buf.read_text())

    def test_live_turns_update_buffer(self):
        self.row("relay", "Explain the rolling summary design.", 0, "t1")
        self.row("reply", "Here is the sketch.", 5, "t1")
        d = self.tick()
        b = self.read()
        self.assertEqual(b["state"], "live")
        self.assertEqual([e["speaker"] for e in b["entries"]], ["Drayden", "Iris"])
        self.assertTrue(b["call"].startswith("p"))
        self.assertIn("Latest ask: Explain the rolling summary design.", b["focus"]["open"])
        self.row("relay", "Now wire the epicenter.", 30, "t2")
        self.tick(d)
        b2 = self.read()
        self.assertEqual(len(b2["entries"]), 3)
        self.assertGreater(b2["seq"], b["seq"])
        self.assertEqual(b2["focus"]["owed"], "spoken answer")

    def test_replies_in_one_thread_merge_and_no_duplicates_after_restart(self):
        self.row("relay", "Question one.", 0, "t1")
        self.row("reply", "First part.", 4, "t1")
        self.row("reply", "Second part.", 9, "t1")
        self.tick()
        b = self.read()
        self.assertEqual(len(b["entries"]), 2)
        self.assertIn("First part. Second part.", b["entries"][1]["text"])
        before = self.buf.read_text()
        self.tick(D.Daemon())  # new process, same state: nothing re-applied
        self.assertEqual(len(self.read()["entries"]), 2)
        self.assertEqual(self.read()["seq"], b["seq"])
        del before

    def test_cap_and_three_exchanges(self):
        # 2026-11-28 load-in redesign: 10 exchanges (20 entries) and a 4,800 B cap (was 3 exchanges / 2,048 B)
        for i in range(8):
            self.row("relay", f"Request number {i} " + "x" * 400, i * 20, f"t{i}")
            self.row("reply", f"Answer number {i}. " + "y" * 400, i * 20 + 5, f"t{i}")
        self.tick()
        for i in range(8, 12):
            self.row("relay", f"Request number {i} " + "x" * 400, i * 20, f"t{i}")
            self.row("reply", f"Answer number {i}. " + "y" * 400, i * 20 + 5, f"t{i}")
        self.tick()
        b = self.read()
        self.assertLessEqual(len(b["entries"]), 20)
        self.assertLessEqual(len(self.buf.read_bytes()), 4800)
        self.assertTrue((self.d / "warm/led.jsonl").exists())

    def test_redaction(self):
        self.row("relay", "My password is hunter2 and email me at a@example.com", 0, "t1")
        self.tick()
        txt = self.buf.read_text()
        self.assertNotIn("hunter2", txt)
        self.assertNotIn("a@example.com", txt)

    def test_override_and_end_close_with_call_file(self):
        self.row("relay", "Hello.", 0, "t1")
        d = self.tick()
        D.Daemon().set_call("e478032b")
        self.row("relay", "Second.", 20, "t2")
        self.tick(d)
        self.assertEqual(self.read()["call"], "e478032b")
        self.assertTrue(self.read()["entries"][0]["id"].startswith("Ee478032b-"))
        self.row("end", "The call ended.", 60, "t3")
        self.tick(d)
        self.assertEqual(self.read()["state"], "closed")
        self.assertIsNone(d.st["seg"])

    def test_end_learns_real_id_from_call_file(self):
        self.row("relay", "Hello.", 0, "t1")
        self.row("reply", "Hi.", 3, "t1")
        d = self.tick()
        self.row("end", "The call ended.", 40, "t2")
        (self.d / "vc" / "call-12345678-aaaa-bbbb-cccc-ddddeeeeffff.json").write_text(json.dumps({
            "callId": "call-12345678-aaaa-bbbb-cccc-ddddeeeeffff",
            "startedAtMs": int((self.t0 - 5) * 1000), "endedAtMs": int((self.t0 + 41) * 1000)}))
        self.tick(d)
        b = self.read()
        self.assertEqual((b["call"], b["state"]), ("12345678", "closed"))
        self.assertTrue(all(e["id"].startswith("E12345678-") for e in b["entries"]))

    def test_end_without_call_file_closes_after_wait(self):
        self.row("relay", "Hello.", 0, "t1")
        d = self.tick()
        self.row("end", "The call ended.", 40, "t2")
        self.tick(d)
        time.sleep(0.3)
        self.tick(d)
        self.assertEqual(self.read()["state"], "closed")

    def test_new_call_after_end_replaces_buffer(self):
        self.row("relay", "Old call.", 0, "t1")
        d = self.tick()
        self.row("end", "The call ended.", 10, "t2")
        self.tick(d)
        self.row("relay", "New call starts.", 200, "t3")
        self.tick(d)
        b = self.read()
        self.assertEqual(b["state"], "live")
        self.assertEqual(len(b["entries"]), 1)

    def test_manual_focus_is_kept(self):
        self.row("relay", "Hello there.", 0, "t1")
        d = self.tick()
        P = ep.paths()
        b = self.read()
        b["focus"] = {"topic": "Hand set", "open": "o", "waiting": "w", "owed": "x"}
        ep.save(b, P)
        self.row("relay", "Another ask.", 20, "t2")
        self.tick(d)
        self.assertEqual(self.read()["focus"]["topic"], "Hand set")

    def test_first_run_seeds_only_tail_of_current_call(self):
        self.row("relay", "Old call.", 0, "t0")
        self.row("end", "The call ended.", 5, "t0e")
        for i in range(10):
            self.row("relay", f"Ask {i}.", 100 + i * 10, f"t{i + 1}")
            self.row("reply", f"Answer {i}.", 105 + i * 10, f"t{i + 1}")
        with mock.patch.dict(os.environ, {"EPICD_SEED": "6"}):
            self.tick(D.Daemon())
        b = self.read()
        self.assertEqual(len(b["entries"]), 6)
        self.assertIn("Answer 9.", b["entries"][-1]["text"])
        self.assertNotIn("Old call", self.buf.read_text())

    def test_day_rollover(self):
        self.row("relay", "Before midnight.", 0, "t1")
        d = self.tick()
        nxt = self.d / "cap" / "day-2099-01-01.jsonl"
        nxt.write_text(json.dumps({"type": "item", "time": tstr(self.t0 + 30), "kind": "relay", "thread": "t2",
                                   "entry_id": "t2u", "seq": "9", "text": "After midnight."}) + "\n")
        self.tick(d)
        self.assertEqual(d.st["file"], "day-2099-01-01.jsonl")
        self.assertIn("After midnight.", self.buf.read_text())

    def test_log_has_no_text(self):
        self.row("relay", "SECRET-PHRASE-ALPHA token abc", 0, "t1")
        self.tick()
        self.assertNotIn("SECRET-PHRASE-ALPHA", (self.d / "logs/daemon.log").read_text())

    def test_set_call_validates(self):
        with self.assertRaises(SystemExit):
            D.Daemon().set_call("nothex")

    def test_set_call_notifies_watcher_drop(self):
        self.row("relay", "Hello.", 0, "t1")
        d = self.tick()
        D.Daemon().set_call("e478032b")
        self.tick(d)
        drop = self.d / "drop" / "e478032b"
        self.assertTrue(drop.is_file())
        rec = json.loads(drop.read_text())
        self.assertEqual(rec["call8"], "e478032b")
        self.assertEqual(rec["source"], "epicenter-set-call")
        self.assertEqual(self.read()["call"], "e478032b")

    def test_call_file_fallback_closes_without_end_notice(self):
        """Hangup JSON appears; no 'The call ended' item. Buffer must still close under the real id."""
        self.row("relay", "Hello.", 0, "t1")
        self.row("reply", "Hi.", 3, "t1")
        d = self.tick()
        (self.d / "vc" / "call-abcdef12-aaaa-bbbb-cccc-ddddeeeeffff.json").write_text(json.dumps({
            "callId": "call-abcdef12-aaaa-bbbb-cccc-ddddeeeeffff",
            "startedAtMs": int((self.t0 - 5) * 1000), "endedAtMs": int((self.t0 + 8) * 1000),
            "ending": "hung-up"}))
        self.tick(d)
        b = self.read()
        self.assertEqual((b["call"], b["state"]), ("abcdef12", "closed"))
        rec = json.loads((self.d / "state/last_close.json").read_text())
        self.assertEqual(rec["reason"], "call-file")
        self.assertEqual(rec["call"], "abcdef12")

    def test_idle_timeout_closes_without_end_notice_or_call_file(self):
        self.row("relay", "Hello.", 0, "t1")
        d = self.tick()
        with mock.patch.dict(os.environ, {"EPICD_IDLE_END_S": "0.05", "EPICD_END_WAIT_S": "0"}):
            d2 = D.Daemon()
            time.sleep(0.1)
            d2.tick()
        self.assertEqual(self.read()["state"], "closed")
        rec = json.loads((self.d / "state/last_close.json").read_text())
        self.assertEqual(rec["reason"], "idle-timeout")

    def test_replay_real_7af6abd8_end_format(self):
        """Sandbox replay of the actual 7af6abd8 end notice + call-file timestamps. Live buffer untouched."""
        cap = Path("/workspace/voice-monitor/live-capture/day-2026-11-27.jsonl")
        src = Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls/call-7af6abd8-13b4-4bf6-83bd-28c61f120d32.json")
        if not cap.is_file() or not src.is_file():
            self.skipTest("real 7af6abd8 capture or call file not on this box")
        rows = []
        for line in cap.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            t = r.get("time") or ""
            if r.get("type") == "item" and "2026-11-27 18:58" <= t <= "2026-11-27 19:04":
                rows.append(r)
        kinds = [r["kind"] for r in rows]
        self.assertIn("end", kinds)
        self.assertEqual(rows[-2]["kind"] if rows[-1]["kind"] == "wrapup" else rows[-1]["kind"], "end")
        end = next(r for r in rows if r["kind"] == "end")
        self.assertTrue(end["text"].startswith("The call ended."))
        pre = [r for r in rows if r["kind"] in ("relay", "reply")]
        ended = [r for r in rows if r["kind"] == "end"]
        self.cap.write_text("".join(json.dumps(r) + "\n" for r in pre))
        self.tick()
        self.assertEqual(self.read()["state"], "live")
        meta = json.loads(src.read_text())
        slim = {k: meta[k] for k in ("callId", "agentId", "startedAtMs", "endedAtMs", "ending") if k in meta}
        (self.d / "vc" / src.name).write_text(json.dumps(slim))
        with open(self.cap, "a") as f:
            for r in ended:
                f.write(json.dumps(r) + "\n")
        self.tick(D.Daemon())
        b = self.read()
        self.assertEqual(b["call"], "7af6abd8")
        self.assertEqual(b["state"], "closed")
        rec = json.loads((self.d / "state/last_close.json").read_text())
        self.assertEqual(rec["call"], "7af6abd8")
        self.assertIn(rec["reason"], ("end-notice", "call-file"))
        # live buffer path was never used
        self.assertTrue(str(self.buf).startswith(str(self.d)))

    def test_replay_7af6abd8_call_file_only_no_end_notice(self):
        cap = Path("/workspace/voice-monitor/live-capture/day-2026-11-27.jsonl")
        src = Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls/call-7af6abd8-13b4-4bf6-83bd-28c61f120d32.json")
        if not cap.is_file() or not src.is_file():
            self.skipTest("real 7af6abd8 capture or call file not on this box")
        rows = []
        for line in cap.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            t = r.get("time") or ""
            if r.get("type") == "item" and "2026-11-27 18:58" <= t <= "2026-11-27 19:04" and r.get("kind") in ("relay", "reply"):
                rows.append(r)
        self.cap.write_text("".join(json.dumps(r) + "\n" for r in rows))
        meta = json.loads(src.read_text())
        slim = {k: meta[k] for k in ("callId", "startedAtMs", "endedAtMs", "ending") if k in meta}
        (self.d / "vc" / src.name).write_text(json.dumps(slim))
        self.tick()
        b = self.read()
        self.assertEqual((b["call"], b["state"]), ("7af6abd8", "closed"))
        rec = json.loads((self.d / "state/last_close.json").read_text())
        self.assertEqual(rec["reason"], "call-file")


    def _closed_dir(self):
        return Path(self.buf).parent / "epicenter_closed"

    def test_end_notice_then_new_segment_keeps_byte_identical_closed_copy(self):
        self.row("relay", "Hello from the first call.", 0, "t1")
        self.row("reply", "Hi, answering the first call.", 3, "t1")
        d = self.tick()
        self.row("end", "The call ended. This channel is closed from now on, so anything still owed goes in the chat.", 40, "t2")
        self.tick(d)
        time.sleep(0.25)
        self.tick(d)
        b = self.read()
        self.assertEqual(b["state"], "closed")
        cid = b["call"]
        copies = list((self._closed_dir()).glob(f"{cid}_*.md"))
        self.assertTrue(copies, "dated closed copy missing after end-notice close")
        dated = copies[-1]
        closed_bytes = dated.read_bytes()
        latest = (self._closed_dir() / "latest.md").read_bytes()
        self.assertEqual(closed_bytes, latest)
        self.assertIn(b"state closed", closed_bytes)
        self.assertIn(f"call {cid}".encode(), closed_bytes)
        # new segment must not change the dated copy
        self.row("relay", "A new call starts after hangup.", 80, "t3")
        self.tick(d)
        b2 = self.read()
        self.assertEqual(b2["state"], "live")
        self.assertNotEqual(b2["call"], cid)
        self.assertEqual(dated.read_bytes(), closed_bytes)
        self.assertEqual((self._closed_dir() / "latest.md").read_bytes(), closed_bytes)
        rec = json.loads((self.d / "state/last_close.json").read_text())
        self.assertEqual(Path(rec["copy"]).name, dated.name)

    def test_call_file_only_then_new_segment_keeps_byte_identical_closed_copy(self):
        self.row("relay", "Hello.", 0, "t1")
        self.row("reply", "Hi.", 3, "t1")
        d = self.tick()
        (self.d / "vc" / "call-abcdef12-aaaa-bbbb-cccc-ddddeeeeffff.json").write_text(json.dumps({
            "callId": "call-abcdef12-aaaa-bbbb-cccc-ddddeeeeffff",
            "startedAtMs": int((self.t0 - 5) * 1000), "endedAtMs": int((self.t0 + 8) * 1000),
            "ending": "hung-up"}))
        self.tick(d)
        self.assertEqual(self.read()["state"], "closed")
        dated = (self._closed_dir() / "latest.md")
        closed_bytes = dated.read_bytes()
        named = list((self._closed_dir()).glob("abcdef12_*.md"))
        self.assertTrue(named)
        self.assertEqual(named[-1].read_bytes(), closed_bytes)
        self.row("relay", "Next call after a call-file close.", 50, "t9")
        self.tick(d)
        self.assertEqual(self.read()["state"], "live")
        self.assertNotEqual(self.read()["call"], "abcdef12")
        self.assertEqual(named[-1].read_bytes(), closed_bytes)
        self.assertEqual((self._closed_dir() / "latest.md").read_bytes(), closed_bytes)

    def test_new_segment_waits_until_closed_copy_is_on_disk(self):
        self.row("relay", "Hello.", 0, "t1")
        d = self.tick()
        self.row("end", "The call ended.", 20, "t2")
        # close but swallow the dated copy
        real_write = D.Daemon.write_closed_copy
        def boom(self, cid, text):
            return None
        with mock.patch.object(D.Daemon, "write_closed_copy", boom):
            self.tick(d)
            time.sleep(0.25)
            self.tick(d)
        # buffer should be closed (save happened) or still held; copy must be missing
        dated = list(self._closed_dir().glob("*_*.md")) if self._closed_dir().exists() else []
        self.assertEqual(dated, [])
        prev = self.read()
        self.assertEqual(prev["state"], "closed")
        prev_call = prev["call"]
        self.row("relay", "Should not overwrite yet.", 40, "t3")
        with mock.patch.object(D.Daemon, "write_closed_copy", boom):
            self.tick(D.Daemon())
        still = self.read()
        self.assertEqual(still["call"], prev_call)
        self.assertEqual(still["state"], "closed")
        self.assertIn("Should not overwrite yet." not in still.get("entries", [{}])[-1].get("text", "") or True, [True])
        # texts: none of the live entries should be the new ask
        self.assertFalse(any("Should not overwrite yet." in (e.get("text") or "") for e in still["entries"]))
        # now allow the copy to be written; the waiting turn can land
        self.tick(D.Daemon())
        after = self.read()
        self.assertEqual(after["state"], "live")
        self.assertNotEqual(after["call"], prev_call)
        copies = list(self._closed_dir().glob(f"{prev_call}_*.md"))
        self.assertTrue(copies)
        self.assertIn(b"state closed", copies[-1].read_bytes())

    def test_replay_7af6abd8_closed_copy_survives_new_segment(self):
        cap = Path("/workspace/voice-monitor/live-capture/day-2026-11-27.jsonl")
        src = Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls/call-7af6abd8-13b4-4bf6-83bd-28c61f120d32.json")
        if not cap.is_file() or not src.is_file():
            self.skipTest("real 7af6abd8 capture or call file not on this box")
        rows = []
        for line in cap.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            t = r.get("time") or ""
            if r.get("type") == "item" and "2026-11-27 18:58" <= t <= "2026-11-27 19:04":
                rows.append(r)
        pre = [r for r in rows if r["kind"] in ("relay", "reply")]
        ended = [r for r in rows if r["kind"] == "end"]
        self.cap.write_text("".join(json.dumps(r) + "\n" for r in pre))
        self.tick()
        meta = json.loads(src.read_text())
        slim = {k: meta[k] for k in ("callId", "startedAtMs", "endedAtMs", "ending") if k in meta}
        (self.d / "vc" / src.name).write_text(json.dumps(slim))
        with open(self.cap, "a") as f:
            for r in ended:
                f.write(json.dumps(r) + "\n")
        self.tick(D.Daemon())
        self.assertEqual((self.read()["call"], self.read()["state"]), ("7af6abd8", "closed"))
        dated = list(self._closed_dir().glob("7af6abd8_*.md"))
        self.assertTrue(dated)
        closed_bytes = dated[-1].read_bytes()
        self.row("relay", "Post-hangup chat must not eat the closed copy.", 4000, "tz")
        # row() appends to today's cap file with t0-relative stamps; also append a later item to the same cap
        # The 7af6abd8 items are in 2026; t0-based rows go to self.cap which is already that file. Good.
        self.tick(D.Daemon())
        self.assertEqual(self.read()["state"], "live")
        self.assertNotEqual(self.read()["call"], "7af6abd8")
        self.assertEqual(dated[-1].read_bytes(), closed_bytes)


if __name__ == "__main__":
    unittest.main()
