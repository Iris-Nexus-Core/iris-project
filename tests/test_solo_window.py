#!/usr/bin/env python3
"""Solo contemplation window (jobs/thinking-box/solo_window.py), Drayden, call f73d47a4, 2026-11-25 ~11:07 PM MST.
Hermetic: temp tree, temp config, temp journal; live files are never read or written.
Run: python3 -B /workspace/iris/tests/test_solo_window.py -v"""
import ast, json, os, socket, subprocess, sys, tempfile, threading, time, unittest
from datetime import datetime
from pathlib import Path

_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
MOD = _PR / "jobs" / "thinking-box"
sys.path.insert(0, str(MOD))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import thinking_box as tb  # noqa: E402
import solo_window as sw  # noqa: E402
import triage as tri  # noqa: E402
import awareness_loop as aw  # noqa: E402
from test_thinking_box import Tree  # noqa: E402

JOURNAL = """# Journal

## 2026-11-25, about 9 AM (after call aaaa1111)

The lighthouse and the harbor came up twice. The harbor felt quieter than the lighthouse.

**Open question for next time.** What does the harbor hold when the lighthouse is dark?

## 2026-11-25, about 1 PM (after call bbbb2222)

Presence, the room, the gulls over the harbor, the cliffs and the lighthouse beam.

Open question: does presence hold in the harbor when no one is watching the lighthouse?

## Hangup contemplation (after call cccc3333): the record versus the hope

The record and the hope. The harbor again, and the cliffs.
"""


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def mst(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=sw.MST).timestamp()


class SoloTree(Tree):
    def setUp(self):
        super().setUp()
        (self.r / "journal.md").write_text(JOURNAL)
        (self.r / "words.jsonl").write_text("")

    def tearDown(self):
        leaked = sw.GUARD.active
        sw.GUARD.active = 0  # never let one test's open session block the next test's network checks
        super().tearDown()
        self.assertEqual(leaked, 0, "a solo session was left open")

    def solo_cfg(self, **kw):
        block = dict(enabled=True, solo_window_enabled=True, solo_dir=str(self.r / "solo"),
                     solo_journal_path=str(self.r / "journal.md"), awareness_loop_enabled=True,
                     awareness_live_words_path=str(self.r / "words.jsonl"), solo_step_seconds=1.0)
        block.update(kw)
        self.write_cfg(**block)
        return tb.load_config(self.cfgfile)

    def records(self):
        out = []
        for f in sorted((self.r / "solo").glob("*.jsonl")):
            out += [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
        return out

    def window(self):
        return [{"key": "k2", "side": "drayden", "text": "the harbor and the lighthouse and the cliffs tonight"},
                {"key": "k1", "side": "iris", "text": "the gulls circle the harbor; the lighthouse beam sweeps the cliffs"}]

    def run_session(self, cfg, seconds=60, steps=40, clock=None, perceive=None, base_threads=None):
        c = clock or Clock(mst(2026, 11, 25, 14))
        w = sw.SoloWindow(tri.tokens, self.r / "state" / "solo.json", None, clock=c)
        ok = w.start(cfg, {k: cfg[k] for k in aw.DEFAULTS}, self.window(), base_threads or [], "now (test)", seconds,
                     perceive or (lambda: {"mode": "full", "guest_here": False, "audio": {"state": "stale"}}))
        self.assertTrue(ok)
        summ = None
        for _ in range(steps):
            c.t += cfg["solo_step_seconds"]
            summ = w.tick(perceive or (lambda: {"mode": "full", "guest_here": False, "audio": {"state": "stale"}}))
            if summ:
                break
        return w, summ, c


class TestSoloConfig(SoloTree):
    def test_defaults_off_and_clamps(self):
        self.write_cfg(enabled=True)
        c = tb.load_config(self.cfgfile)
        self.assertFalse(c["solo_window_enabled"])
        self.assertEqual((c["solo_interval_minutes"], c["solo_duration_minutes"], c["solo_quiet_start"], c["solo_quiet_end"]),
                         (180.0, 10.0, "23:00", "06:00"))
        self.assertEqual((c["solo_quiet_start_min"], c["solo_quiet_end_min"]), (23 * 60, 6 * 60))
        self.assertFalse(c["model_enabled"])
        c = self.solo_cfg(solo_window_enabled="yes", solo_interval_minutes=1, solo_quiet_start="25:99",
                          solo_max_records_per_session=10 ** 9, solo_step_seconds="bad")
        self.assertFalse(c["solo_window_enabled"])  # only a real true turns it on
        self.assertEqual(c["solo_interval_minutes"], 15.0)
        self.assertEqual(c["solo_quiet_start_min"], 23 * 60)
        self.assertEqual(c["solo_max_records_per_session"], 20000)
        self.assertEqual(c["solo_step_seconds"], 2.0)

    def test_live_config_keeps_model_off(self):
        live = json.loads((_PR / "config" / "thinking_box.json").read_text())["thinking_box"]
        self.assertIs(live.get("model_enabled"), False)
        self.assertIn("solo_window_enabled", live)


class TestSeed(SoloTree):
    def test_latest_open_question_verbatim(self):
        s = sw.read_seed(self.r / "journal.md")
        self.assertEqual(s["source"], "open_question")
        self.assertEqual(s["text"], "does presence hold in the harbor when no one is watching the lighthouse?")
        self.assertFalse(s["latest_entry_has_open_question"])
        self.assertTrue(s["latest_heading"].startswith("Hangup contemplation"))

    def test_bold_form_and_fallback_heading(self):
        (self.r / "j2.md").write_text("## one\n\n**Open question for next time.** Why the harbor?\n")
        self.assertEqual(sw.read_seed(self.r / "j2.md")["text"], "Why the harbor?")
        (self.r / "j3.md").write_text("## first\n\ntext\n\n## second heading here\n\nmore\n")
        s = sw.read_seed(self.r / "j3.md")
        self.assertEqual((s["source"], s["text"]), ("latest_heading", "second heading here"))
        self.assertIsNone(sw.read_seed(self.r / "missing.md"))

    def test_repeat_skip_after_three(self):
        newest = "does presence hold in the harbor when no one is watching the lighthouse?"
        older = "What does the harbor hold when the lighthouse is dark?"
        # fewer than 3 repeats: still the latest question
        s = sw.choose_seed(self.r / "journal.md", recent_texts=[newest, newest])
        self.assertEqual(s["text"], newest)
        self.assertNotIn("skipped_repeat", s)
        # 3 consecutive uses of the newest question: skip it, pick the next-newest
        s = sw.choose_seed(self.r / "journal.md", recent_texts=[newest, newest, newest])
        self.assertEqual(s["text"], older)
        self.assertEqual(s["source"], "open_question")
        self.assertEqual(s["skipped_repeat"], newest)
        self.assertFalse(s["skip_failed"])
        self.assertIn("last 3 consecutive", s["skip_reason"])

    def test_repeat_skip_falls_back_to_heading(self):
        (self.r / "j4.md").write_text(
            "## older heading\n\nOpen question: only question in this journal?\n\n"
            "## Hangup contemplation (after call cccc3333): the record versus the hope\n\nNo question here.\n")
        q = "only question in this journal?"
        s = sw.choose_seed(self.r / "j4.md", recent_texts=[q, q, q])
        self.assertEqual((s["source"], s["text"]), ("latest_heading", "Hangup contemplation (after call cccc3333): the record versus the hope"))
        self.assertEqual(s["skipped_repeat"], q)
        self.assertFalse(s["skip_failed"])

    def test_repeat_skip_last_resort_keeps_seed(self):
        (self.r / "j5.md").write_text("## only heading\n\nOpen question: the only question?\n")
        q = "the only question?"
        s = sw.choose_seed(self.r / "j5.md", recent_texts=[q] * 3)
        # heading text differs from the question, so heading is the alternative
        self.assertEqual((s["source"], s["text"]), ("latest_heading", "only heading"))
        self.assertFalse(s["skip_failed"])
        # when the heading is the repeated seed itself (no open questions), keep it
        (self.r / "j6.md").write_text("## only heading\n\nNo question here.\n")
        s = sw.choose_seed(self.r / "j6.md", recent_texts=["only heading"] * 3)
        self.assertEqual((s["source"], s["text"]), ("latest_heading", "only heading"))
        self.assertTrue(s["skip_failed"])

    def test_session_records_recent_seeds_and_skips(self):
        c = self.solo_cfg()
        newest = "does presence hold in the harbor when no one is watching the lighthouse?"
        older = "What does the harbor hold when the lighthouse is dark?"
        logs = []

        class Log:
            def info(self, msg, *a):
                logs.append(msg % a if a else msg)

        for i in range(3):
            clk = Clock(mst(2026, 11, 25, 14) + i * 600)
            w = sw.SoloWindow(tri.tokens, self.r / "state" / "solo.json", Log(), clock=clk)
            self.assertTrue(w.start(c, {k: c[k] for k in aw.DEFAULTS}, self.window(), [], "now (test)", 10,
                                    lambda: {"mode": "full", "guest_here": False, "audio": {"state": "stale"}}))
            self.assertEqual(w.sess["seed"]["text"], newest)
            w.end("test")
        st = json.loads((self.r / "state" / "solo.json").read_text())
        self.assertEqual([r["text"] for r in st["recent_seeds"]], [newest, newest, newest])
        clk = Clock(mst(2026, 11, 25, 14) + 2000)
        w = sw.SoloWindow(tri.tokens, self.r / "state" / "solo.json", Log(), clock=clk)
        self.assertTrue(w.start(c, {k: c[k] for k in aw.DEFAULTS}, self.window(), [], "now (test)", 10,
                                lambda: {"mode": "full", "guest_here": False, "audio": {"state": "stale"}}))
        self.assertEqual(w.sess["seed"]["text"], older)
        self.assertEqual(w.sess["seed"]["skipped_repeat"], newest)
        start = [r for r in self.records() if r["type"] == "session_start"][-1]
        self.assertEqual(start["seed"]["text"], older)
        self.assertEqual(start["seed"]["skipped_repeat"], newest)
        self.assertTrue(any("SOLO seed skipped" in ln and "using open_question line" in ln for ln in logs))
        w.end("test")
        st = json.loads((self.r / "state" / "solo.json").read_text())
        self.assertEqual(st["recent_seeds"][-1]["text"], older)


class TestSchedule(SoloTree):
    def test_slots_and_quiet_hours(self):
        c = self.solo_cfg()
        day = sw.slots_between(c, mst(2026, 11, 26, 0), mst(2026, 11, 26, 23, 59))
        self.assertEqual([datetime.fromtimestamp(t, sw.MST).hour for t in day], [6, 9, 12, 15, 18, 21])
        self.assertTrue(sw.in_quiet_hours(c, mst(2026, 11, 25, 23, 30)))
        self.assertTrue(sw.in_quiet_hours(c, mst(2026, 11, 26, 5, 59)))
        self.assertFalse(sw.in_quiet_hours(c, mst(2026, 11, 26, 6, 0)))
        self.assertEqual(datetime.fromtimestamp(sw.next_slot(c, mst(2026, 11, 25, 23, 20)), sw.MST).hour, 6)
        c2 = self.solo_cfg(solo_quiet_start="00:00", solo_quiet_end="00:00")
        self.assertEqual(len(sw.slots_between(c2, mst(2026, 11, 26, 0), mst(2026, 11, 26, 23, 59))), 8)

    def test_due_waits_for_idle_and_skips_after_grace(self):
        c = self.solo_cfg()
        clk = Clock(mst(2026, 11, 26, 8, 0))
        w = sw.SoloWindow(tri.tokens, self.r / "state" / "solo.json", None, clock=clk)
        w.arm(c)
        clk.t = mst(2026, 11, 26, 9, 5)
        slot, why = w.due(c, clk.t, idle_s=30)
        self.assertIsNone(slot)
        self.assertIn("activity", why)
        slot, why = w.due(c, clk.t, idle_s=3600)
        self.assertEqual(datetime.fromtimestamp(slot, sw.MST).hour, 9)
        clk.t = mst(2026, 11, 26, 10, 30)  # past the 60-minute grace without running
        slot, why = w.due(c, clk.t, idle_s=30)
        self.assertIsNone(slot)
        sk = [r for r in self.records() if r["type"] == "slot_skipped"]
        self.assertEqual(len(sk), 1)
        self.assertIsNone(w.due(c, clk.t, idle_s=30)[0])
        self.assertEqual(len([r for r in self.records() if r["type"] == "slot_skipped"]), 1)  # reported once

    def test_slots_before_arming_are_ignored(self):
        c = self.solo_cfg()
        clk = Clock(mst(2026, 11, 26, 9, 20))  # armed after the 9:00 slot started
        w = sw.SoloWindow(tri.tokens, self.r / "state" / "solo.json", None, clock=clk)
        w.arm(c)
        self.assertEqual(w.due(c, clk.t, idle_s=10 ** 6), (None, None))
        self.assertEqual(self.records(), [])

    def test_quiet_hours_block_a_due_slot(self):
        c = self.solo_cfg(solo_quiet_start="21:30", solo_quiet_end="06:00")
        clk = Clock(mst(2026, 11, 26, 20, 0))
        w = sw.SoloWindow(tri.tokens, self.r / "state" / "solo.json", None, clock=clk)
        w.arm(c)
        clk.t = mst(2026, 11, 26, 21, 40)  # the 21:00 slot is within grace, but quiet hours began at 21:30
        self.assertEqual(w.due(c, clk.t, idle_s=10 ** 6), (None, "quiet hours"))


class TestSession(SoloTree):
    def test_records_are_mechanical_and_complete(self):
        c = self.solo_cfg()
        base = [{"id": 7, "terms": {"harbor": 1.0, "gulls": 0.8}, "weight": 0.5, "born": 0, "fed": 0, "spiked": None, "active": True}]
        w, summ, _ = self.run_session(c, seconds=60, steps=100, base_threads=base)
        self.assertIsNotNone(summ)
        self.assertEqual(base[0]["active"], True)  # the live loop's threads are copied, never mutated
        recs = self.records()
        types = {r["type"] for r in recs}
        self.assertTrue({"session_start", "hop", "snapshot", "summary"} <= types, types)
        for r in recs:
            self.assertNotIn("thought", r)  # the awareness loop's first-person template is dropped
            if r["type"] in ("hop", "return", "quiet", "spike"):
                self.assertEqual(r["label_kind"], "mechanical-template")
            if "label" in r:
                self.assertTrue(r["label"].startswith("mechanical: "))
        start = recs[0]
        self.assertEqual(start["seed"]["text"], "does presence hold in the harbor when no one is watching the lighthouse?")
        self.assertEqual(summ["model_calls"], 0)
        self.assertEqual(summ["network_attempts_blocked"], 0)
        self.assertEqual(summ["ended_reason"], "duration reached")
        self.assertGreater(summ["hops"], 10)
        self.assertTrue(summ["top_terms"])
        self.assertEqual(json.loads((self.r / "solo" / "latest.json").read_text())["session"], summ["session"])
        st = json.loads((self.r / "state" / "solo.json").read_text())
        self.assertNotIn("active", st)
        self.assertEqual(st["history"][-1]["session"], summ["session"])
        self.assertFalse(w.active)
        self.assertEqual(sw.GUARD.active, 0)

    def test_bounded_records_and_file(self):
        c = self.solo_cfg(solo_max_records_per_session=50)
        _, summ, _ = self.run_session(c, seconds=600, steps=700)
        self.assertTrue(summ["truncated"])
        self.assertLessEqual(len(self.records()), 50)
        self.assertEqual(self.records()[-1]["type"], "summary")
        c = self.solo_cfg(solo_max_file_bytes=100000, solo_max_records_per_session=20000, solo_step_seconds=0.5)
        for f in (self.r / "solo").glob("*.jsonl"):
            f.unlink()
        _, summ, _ = self.run_session(c, seconds=3600, steps=7300)
        size = sum(f.stat().st_size for f in (self.r / "solo").glob("*.jsonl"))
        self.assertLessEqual(size, 100000 + 65536)
        self.assertEqual(self.records()[-1]["type"], "summary")

    def test_guest_here_suppresses_audio_and_live_words(self):
        c = self.solo_cfg()
        live = {"mode": "full", "guest_here": True, "audio": {"state": "live", "beats": 90, "level_dbfs_mean": -40.0}}
        (self.r / "words.jsonl").write_text("")
        clk = Clock(mst(2026, 11, 25, 14))
        w = sw.SoloWindow(tri.tokens, None, None, clock=clk)
        w.start(c, {k: c[k] for k in aw.DEFAULTS}, self.window(), [], "now (test)", 30, lambda: live)
        with open(self.r / "words.jsonl", "a") as f:
            f.write(json.dumps({"kind": "final", "text": "harbor harbor lighthouse"}) + "\n")
        off = w.a._words_off
        for _ in range(5):
            clk.t += 1.0
            w.tick(lambda: live)
        self.assertEqual(w.a._words_off, off)  # the words file was not read while Guest is here
        summ = w.end("test")
        snaps = [r for r in self.records() if r["type"] == "snapshot"]
        self.assertTrue(snaps)
        for s in snaps:
            self.assertEqual(s["audio"], {"state": "suppressed (guest_here)"})
        self.assertTrue(summ["guest_here_seen"])

    def test_audio_presence_numbers_only(self):
        a = sw.audio_presence({"state": "live", "fields": ["t_capture", "level_dbfs", "speech", "f0_hz"],
                               "beats": [[1, -40.0, 1, 120.0], [2, -50.0, 0, None]]})
        self.assertEqual(a, {"state": "live", "beats": 2, "level_dbfs_mean": -45.0, "level_dbfs_max": -40.0,
                             "speech_frac": 0.5, "voiced_frac": 0.5})
        self.assertEqual(sw.audio_presence(None), {"state": "off"})
        self.assertEqual(sw.audio_presence({"state": "stale"}), {"state": "stale"})


class TestZeroNetwork(SoloTree):
    def test_guard_blocks_network_only_while_open(self):
        c = self.solo_cfg()
        clk = Clock(mst(2026, 11, 25, 14))
        w = sw.SoloWindow(tri.tokens, None, None, clock=clk)
        w.start(c, {k: c[k] for k in aw.DEFAULTS}, self.window(), [], "now (test)", 30, None)
        with self.assertRaises(PermissionError):
            socket.create_connection(("127.0.0.1", 9), timeout=0.2)
        with self.assertRaises(PermissionError):
            socket.getaddrinfo("example.com", 443)
        import urllib.request
        with self.assertRaises(Exception):
            urllib.request.urlopen("http://127.0.0.1:9/", timeout=0.2)
        summ = w.end("test")
        self.assertGreaterEqual(summ["network_attempts_blocked"], 2)
        self.assertEqual(summ["model_calls"], 0)
        socket.getaddrinfo("localhost", 80)  # guard released after the session

    def test_solo_module_imports_nothing_network(self):
        tree = ast.parse((MOD / "solo_window.py").read_text())
        mods = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                mods |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mods.add((n.module or "").split(".")[0])
        banned = {"socket", "urllib", "http", "requests", "httpx", "aiohttp", "ssl", "openai", "xai_sdk", "websocket",
                  "websockets", "model_client", "budget", "subprocess"}
        self.assertEqual(mods & banned, set())

    def test_box_skips_model_calls_during_a_session(self):
        cfg = self.solo_cfg(model_enabled=True, heartbeat_seconds=1.0)
        b = tb.Box(self.cfgfile)
        b.triage.result = {"relevant": [{"ref": "x", "score": 1}], "thread_terms": ["harbor"]}
        (self.r / "run").mkdir(exist_ok=True)
        (self.r / "run" / "SOLO_NOW").write_text(json.dumps({"seconds": 30}))
        b.solo_beat()
        self.assertTrue(b.solo.active)
        d0 = sw.GUARD.model_denied
        self.assertFalse(b.maybe_think(force=True))
        self.assertFalse(b.maybe_contemplate())
        self.assertEqual(sw.GUARD.model_denied, d0 + 1)
        self.assertIsNone(b._model_thread)
        b.solo.end("test")


class TestBoxIntegration(SoloTree):
    def test_now_request_toggle_off_ends(self):
        cfg = self.solo_cfg(heartbeat_seconds=1.0)
        b = tb.Box(self.cfgfile)
        (self.r / "run").mkdir(exist_ok=True)
        self.assertEqual(tb.cmd_solo(["now", "45"], self.cfgfile), 0)
        b.solo_beat()
        self.assertTrue(b.solo.active)
        self.assertEqual(b.solo.sess["reason"], "now (tbox.py solo now)")
        self.assertFalse((self.r / "run" / "SOLO_NOW").exists())
        self.assertEqual(tb.cmd_solo(["off"], self.cfgfile), 0)
        b.reload()
        b.solo_beat()
        self.assertFalse(b.solo.active)
        self.assertEqual(self.records()[-1]["ended_reason"], "solo_window_enabled false")
        self.assertEqual(tb.cmd_solo(["now"], self.cfgfile), 3)  # refused while off

    def test_disabled_box_never_opens_a_session(self):
        self.solo_cfg(solo_window_enabled=False)
        b = tb.Box(self.cfgfile)
        (self.r / "run").mkdir(exist_ok=True)
        (self.r / "run" / "SOLO_NOW").write_text("{}")
        b.solo_beat()
        self.assertFalse(b.solo.active)

    def test_run_loop_freeze_ends_session(self):
        self.solo_cfg(beats_per_minute=600, solo_step_seconds=0.5, quiet=0.2)
        b = tb.Box(self.cfgfile)
        (self.r / "run").mkdir(exist_ok=True)
        (self.r / "run" / "SOLO_NOW").write_text(json.dumps({"seconds": 60}))
        th = threading.Thread(target=b.run, daemon=True)
        th.start()
        try:
            for _ in range(100):
                if b.solo.active:
                    break
                time.sleep(0.05)
            self.assertTrue(b.solo.active)
            time.sleep(1.5)
            (self.r / "run" / "FREEZE").write_text("held\n")
            for _ in range(100):
                if not b.solo.active:
                    break
                time.sleep(0.05)
            self.assertFalse(b.solo.active)
        finally:
            b.stop.set()
            th.join(timeout=5)
        summ = [r for r in self.records() if r["type"] == "summary"][-1]
        self.assertEqual(summ["ended_reason"], "hard stop (run/FREEZE)")
        self.assertEqual(summ["model_calls"], 0)
        self.assertGreater(summ["steps"], 0)


class TestCloseoutHook(SoloTree):
    def test_brief_and_solo_notices(self):
        c = self.solo_cfg()
        _, summ, _ = self.run_session(c, seconds=30, steps=60)
        rows = sw.latest_summaries(self.r / "solo", 3)
        self.assertEqual(rows[-1]["session"], summ["session"])
        txt = sw.brief(rows)
        self.assertIn("mechanical records", txt)
        self.assertIn("does presence hold in the harbor", txt)
        out = subprocess.run([sys.executable, "-B", str(_PR / "core" / "closeout.py"), "solo-notices", "--dir",
                              str(self.r / "solo")], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(summ["session"], out.stdout)
        t = subprocess.run([sys.executable, "-B", str(_PR / "core" / "closeout.py"), "template", "abcd1234"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(t.returncode, 0)
        self.assertTrue(t.stdout.startswith("call: abcd1234"))
        self.assertNotIn("Solo-window", t.stdout)  # the skeleton itself is unchanged


if __name__ == "__main__":
    unittest.main()
