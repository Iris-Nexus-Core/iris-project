"""Tests for the live-capture (flush-and-buffer) part of voice_monitor.py.

Run:  python3 -m unittest discover -s /workspace/voice-monitor/tests -v
Uses only temporary copies of the index, call files and capture folder (under tests/_tmp);
it never reads or writes the real search index, call files, log or capture files.
"""
import importlib.util, json, os, re, sqlite3, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
VM_PATH = os.environ.get("VM_PATH", os.path.join(HERE, "..", "voice_monitor.py"))
spec = importlib.util.spec_from_file_location("voice_monitor_under_test", VM_PATH)
vm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vm)

TIME_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d MST$")
MIN = 60_000


class LiveCaptureTest(unittest.TestCase):
    def setUp(self):
        os.makedirs(os.path.join(HERE, "_tmp"), exist_ok=True)
        self._td = tempfile.TemporaryDirectory(dir=os.path.join(HERE, "_tmp"))
        d = self._td.name
        self.db = os.path.join(d, "index.db")
        self.voice = os.path.join(d, "voice-calls"); os.makedirs(self.voice)
        self.capdir = os.path.join(d, "live-capture")
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, agent_id TEXT, entry_id TEXT, role TEXT,"
                    " timestamp_ms INTEGER, body TEXT, seq INTEGER, in_main_chat INTEGER, UNIQUE(agent_id, entry_id))")
        con.commit(); con.close()
        self.saved = {k: getattr(vm, k) for k in ("INDEX_DB", "VOICE_DIR", "CAPTURE_DIR", "CAPTURE_SLOTS", "LOG", "BASE")}
        vm.INDEX_DB, vm.VOICE_DIR, vm.CAPTURE_DIR, vm.BASE = self.db, self.voice, self.capdir, d
        vm.CAPTURE_SLOTS = [os.path.join(self.capdir, "capture-state-A.json"), os.path.join(self.capdir, "capture-state-B.json")]
        vm.LOG = os.path.join(d, "monitor.log")
        self.t0 = vm.now_ms() - 30 * MIN
        self.seq = 0

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(vm, k, v)
        self._td.cleanup()

    def add(self, eid, role, t, body, main=0):
        self.seq += 1
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO messages (agent_id, entry_id, role, timestamp_ms, body, seq, in_main_chat) VALUES (?,?,?,?,?,?,?)",
                    (vm.AGENT_ID, eid, role, t, body, self.seq, main))
        con.commit(); con.close()

    def call_file(self, cid, start, end, nudges):
        with open(os.path.join(self.voice, f"{cid}.json"), "w") as f:
            json.dump({"callId": cid, "startedAtMs": start, "endedAtMs": end, "ending": "hung-up", "turns": [],
                       "nudges": [{"id": f"n{i}", "request": r, "atMs": start + 1000} for i, r in enumerate(nudges)]}, f)

    def lines(self, t=None):
        p = vm.capture_file_for(t if t is not None else self.t0)
        return list(vm.read_jsonl(p))

    def tick(self, cap, at):
        if vm.capture_tick(cap, at):
            cap["seq"] = vm._save_slots(vm.CAPTURE_SLOTS, cap["st"], cap["seq"])

    def log_text(self):
        if not os.path.exists(vm.LOG):
            return ""
        with open(vm.LOG) as f:
            return f.read()

    def test_items_written_with_required_fields(self):
        self.add("t1u", "user", self.t0, "Look something up for me")
        self.add("t1s5", "assistant", self.t0 + 4000, "On it.")
        self.add("t9u", "user", self.t0 + 5000, "main chat, not captured", main=1)
        cap = vm.capture_open()
        self.tick(cap, self.t0 + 6000)
        items = [o for o in self.lines() if o["type"] == "item"]
        self.assertEqual([o["entry_id"] for o in items], ["t1u", "t1s5"])
        for o in items:
            for k in ("time", "source", "speaker", "role", "text"):
                self.assertIn(k, o)
            self.assertRegex(o["time"], TIME_RE)
        self.assertEqual(items[0]["text"], "Look something up for me")
        self.assertEqual(items[1]["role"], "assistant")
        self.assertEqual(items[1]["thread"], "t1")

    def test_no_duplicates_after_crash_before_state_save(self):
        self.add("t1u", "user", self.t0, "first")
        cap = vm.capture_open()
        vm.capture_tick(cap, self.t0 + 1000)          # line on disk, state NOT saved (simulated crash)
        cap2 = vm.capture_open()
        self.add("t2u", "user", self.t0 + 2000, "second")
        self.tick(cap2, self.t0 + 3000)
        ids = [o["entry_id"] for o in self.lines() if o["type"] == "item"]
        self.assertEqual(ids, ["t1u", "t2u"])

    def test_torn_last_line_is_isolated(self):
        self.add("t1u", "user", self.t0, "first")
        cap = vm.capture_open()
        self.tick(cap, self.t0 + 1000)
        with open(vm.capture_file_for(self.t0), "a") as f:
            f.write('{"type": "item", "entry_id": "half-writ')  # crash mid-write
        self.add("t2u", "user", self.t0 + 2000, "second")
        self.tick(cap, self.t0 + 3000)
        ids = [o["entry_id"] for o in self.lines() if o["type"] == "item"]
        self.assertEqual(ids, ["t1u", "t2u"])

    def test_reconciled_when_call_file_appears(self):
        self.add("t1u", "user", self.t0 + 10_000, "Find the  report")
        self.add("t1s2", "assistant", self.t0 + 15_000, "Here it is.")
        cap = vm.capture_open()
        self.tick(cap, self.t0 + 20_000)
        self.call_file("call-aaa", self.t0, self.t0 + 60_000, ["Find the report"])
        self.add("t2u", "user", self.t0 + 61_000, vm.END_MARKER + " This channel is closed.")
        self.add("t1s3", "assistant", self.t0 + 100_000, "Late answer after hang-up.")
        self.tick(cap, self.t0 + 101_000)
        rec = [o for o in self.lines() if o["type"] == "reconciled"]
        got = sorted(e for o in rec for e in o["entry_ids"])
        self.assertEqual(got, ["t1s2", "t1s3", "t1u", "t2u"])
        self.assertTrue(all(o["call_id"] == "call-aaa" for o in rec))
        self.assertIn("CAPTURE-RECONCILED", self.log_text())
        self.assertEqual(len([o for o in self.lines() if o["type"] == "item"]), 4)  # capture kept

    def test_kept_after_grace_then_late_reconcile(self):
        self.add("t1u", "user", self.t0, "request on a call that crashes")
        self.add("t1s2", "assistant", self.t0 + 3000, "reply")
        cap = vm.capture_open()
        self.tick(cap, self.t0 + 5000)
        self.tick(cap, self.t0 + 9 * MIN)
        self.assertNotIn("CAPTURE-KEPT", self.log_text())
        self.tick(cap, self.t0 + 3000 + vm.GRACE_SEC * 1000)
        kept = [o for o in self.lines() if o["type"] == "kept"]
        self.assertEqual(len(kept), 1)
        self.assertEqual(sorted(kept[0]["entry_ids"]), ["t1s2", "t1u"])
        self.assertIn("CAPTURE-KEPT", self.log_text())
        self.tick(cap, self.t0 + 20 * MIN)                  # not repeated
        self.assertEqual(self.log_text().count("CAPTURE-KEPT"), 1)
        self.call_file("call-late", self.t0 - 1000, self.t0 + 60_000, ["request on a call that crashes"])
        self.tick(cap, self.t0 + 21 * MIN)
        rec = [o for o in self.lines() if o["type"] == "reconciled"]
        self.assertEqual(len(rec), 1)
        self.assertEqual(sorted(rec[0]["previously_kept"]), ["t1s2", "t1u"])

    def test_crashed_call_relay_not_given_to_next_call(self):
        self.add("t1u", "user", self.t0, "asked on the call that crashed")
        self.add("t2u", "user", self.t0 + 80_000, "asked on the next call")
        self.call_file("call-next", self.t0 + 61_000, self.t0 + 5 * MIN, ["asked on the next call"])
        cap = vm.capture_open()
        self.tick(cap, self.t0 + 6 * MIN)
        st = cap["st"]["items"]
        self.assertIsNone(st["t1u"]["call"])
        self.assertEqual(st["t2u"]["call"], "call-next")

    def test_state_rotation_survives_corrupt_slot(self):
        self.add("t1u", "user", self.t0, "x")
        cap = vm.capture_open()
        self.tick(cap, self.t0 + 1000)
        self.add("t2u", "user", self.t0 + 2000, "y")
        self.tick(cap, self.t0 + 3000)
        newest = vm.CAPTURE_SLOTS[cap["seq"] % 2]
        with open(newest, "w") as f:
            f.write('{"seq": 99, "data": {tor')
        data, seq = vm._load_slots(vm.CAPTURE_SLOTS)
        self.assertEqual(seq, cap["seq"] - 1)
        self.assertIn("t1u", data["items"])


if __name__ == "__main__":
    unittest.main()
