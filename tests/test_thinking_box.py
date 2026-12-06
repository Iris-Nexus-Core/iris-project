#!/usr/bin/env python3
"""Thinking box v1 plumbing (jobs/thinking-box/), directed by Drayden on voice call 8d6121ae,
2026-11-24 about 10:15 PM MST. Hermetic: every test uses a temp tree and a temp config; the live
sources are never read or written. Run: python3 /workspace/iris/tests/test_thinking_box.py -v"""
import ast, io, json, os, signal, subprocess, sys, tempfile, time, unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

import importlib.util as _ilu
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
MOD = _PR / "jobs" / "thinking-box"
sys.path.insert(0, str(MOD))
import thinking_box as tb  # noqa: E402
import triage as tri  # noqa: E402
import budget as bud  # noqa: E402
import model_client as mc  # noqa: E402

NOW = 1795640000.0  # 2026-11-24 evening


def item(eid, text, role="user", kind="relay", time_s="2026-11-24 22:00:00 MST"):
    return json.dumps({"type": "item", "time": time_s, "role": role, "kind": kind, "entry_id": eid, "text": text, "call_id": None}) + "\n"


class Tree(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("THINKING_BOX_CONFIG", "THINKING_BOX_ENABLED", "XAI_API_KEY")}
        os.environ.pop("THINKING_BOX_ENABLED", None)
        os.environ.pop("XAI_API_KEY", None)  # tests never reach the network, even by accident
        self.tmp = tempfile.TemporaryDirectory()
        r = self.r = Path(self.tmp.name)
        for d in ("live", "calls", "hot", "sum"):
            (r / d).mkdir()
        (r / "manifest.jsonl").write_text("")
        (r / "sum" / "SUMMARIES.md").write_text("# S\n\n## block one\nold\n\n## block two\nnewest summary\n")
        (r / "hot" / "HOT_START.txt").write_text("hot start text\n")
        self.cfgfile = r / "cfg.json"
        self.write_cfg()
        os.environ["THINKING_BOX_CONFIG"] = str(self.cfgfile)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def write_cfg(self, **kw):
        r = self.r
        block = {"enabled": kw.pop("enabled", False), "heartbeat_seconds": kw.pop("heartbeat_seconds", 60),
                 "quiet_seconds_after_turn": kw.pop("quiet", 20), "freeze_poll_seconds": 0.05,
                 "backfill_hours_on_first_run": 1e6,
                 "paths": {"state_dir": str(r / "state"), "run_dir": str(r / "run"), "log_dir": str(r / "logs"),
                           "handoff_dir": str(r / "handoff"), "live_capture_dir": str(r / "live"),
                           "voice_calls_dir": str(r / "calls"), "manifest": str(r / "manifest.jsonl"),
                           "summary_files": [str(r / "sum" / "SUMMARIES.md"), str(r / "hot" / "HOT_START.txt"), str(r / "hot" / "nope.md")],
                           "activity": [{"name": "live", "mode": "user_lines", "path": str(r / "live"), "glob": "day-*.jsonl"},
                                        {"name": "index", "mode": "user_index", "path": str(r / "index.db"), "agent_id": "A"},
                                        {"name": "turn-ping", "mode": "file", "path": str(r / "run" / "TURN")}]}}
        block.update(kw)
        self.cfgfile.write_text(json.dumps({"thinking_box": block}))

    def cfg(self):
        return tb.load_config(self.cfgfile)

    def live(self, text, name="day-2026-11-24.jsonl"):
        with open(self.r / "live" / name, "a") as f:
            f.write(text)


class TestToggle(Tree):
    def test_code_defaults_off_66_bpm_and_live_config_loads(self):
        # code defaults: OFF, 66 BPM (Drayden, 10:21 PM MST). The live config is Drayden's to set
        # (ON at 10:35 PM MST, 1800 BPM at 10:44 PM MST), so only its validity is checked.
        self.assertFalse(tb.DEFAULTS["enabled"])
        self.assertEqual(tb.DEFAULTS["beats_per_minute"], 66.0)
        c = tb.load_config(self.r / "empty.json")
        self.assertAlmostEqual(c["heartbeat_seconds"], 60 / 66, places=6)
        os.environ.pop("THINKING_BOX_CONFIG")
        live = tb.load_config(tb.DEFAULT_CONFIG)
        self.assertTrue(tb.BPM_MIN <= live["beats_per_minute"] <= tb.BPM_MAX)

    def test_missing_config_is_off(self):
        self.assertFalse(tb.load_config(self.r / "missing.json")["enabled"])

    def test_env_override(self):
        os.environ["THINKING_BOX_ENABLED"] = "1"
        self.assertTrue(self.cfg()["enabled"])
        os.environ["THINKING_BOX_ENABLED"] = "0"
        self.write_cfg(enabled=True)
        self.assertFalse(self.cfg()["enabled"])

    def test_bpm_clamp_and_bad_values(self):
        self.write_cfg(beats_per_minute=50000)
        self.assertEqual(self.cfg()["beats_per_minute"], tb.BPM_MAX)  # 3600 since 10:44 PM MST
        self.assertAlmostEqual(self.cfg()["heartbeat_seconds"], 60 / tb.BPM_MAX)
        self.write_cfg(beats_per_minute=0)
        self.assertEqual(self.cfg()["beats_per_minute"], 1.0)
        self.write_cfg(beats_per_minute="x")
        self.assertEqual(self.cfg()["beats_per_minute"], 66.0)
        self.write_cfg(beats_per_minute=120)  # wins over a legacy heartbeat_seconds
        self.assertAlmostEqual(self.cfg()["heartbeat_seconds"], 0.5)

    def test_bpm_knob_show_set_relative_clamp(self):
        self.write_cfg(beats_per_minute=66)
        def run(*a):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = tb.cmd_bpm(*a, path=self.cfgfile)
            return rc, out.getvalue()
        self.assertIn("66 BPM (0.909 s per beat)", run(None)[1])
        self.assertEqual(run("+10")[0], 0)
        self.assertEqual(self.cfg()["beats_per_minute"], 76.0)
        run("-30")
        self.assertEqual(self.cfg()["beats_per_minute"], 46.0)
        run("90")
        self.assertEqual(self.cfg()["beats_per_minute"], 90.0)
        rc, out = run("+100000")
        self.assertIn("clamped", out)
        self.assertEqual(self.cfg()["beats_per_minute"], tb.BPM_MAX)
        run("-500000")
        self.assertEqual(self.cfg()["beats_per_minute"], 1.0)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(run("fast")[0], 2)
        self.assertEqual(self.cfg()["beats_per_minute"], 1.0)
        raw = json.loads(self.cfgfile.read_text())["thinking_box"]
        self.assertFalse(raw["enabled"])  # the knob touches only the BPM
        self.assertNotIn("heartbeat_seconds", raw)
        self.assertIn("BPM set by knob", (self.r / "logs" / "thinking_box.log").read_text())

    def test_start_refuses_when_off(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(tb.cmd_start(), 3)
        self.assertFalse((self.r / "run" / "thinking_box.pid").exists())
        with redirect_stderr(io.StringIO()):
            self.assertEqual(tb.cmd_run(), 3)


class TestIngest(Tree):
    def test_live_turns_both_sides_newest_first_no_double_count(self):
        self.live(item("a", "Drayden asks X") + item("b", "Iris answers X", role="assistant", kind="reply", time_s="2026-11-24 22:00:05 MST"))
        st, stats = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual(stats["live_turns"], 2)
        turns = st["window"]["turns"]
        self.assertEqual([t["text"] for t in turns], ["Iris answers X", "Drayden asks X"])
        self.assertEqual(turns[0]["side"], "iris")
        self.assertTrue(turns[1]["side"].startswith("drayden"))
        again, stats2 = tb.beat(st, self.cfg(), now=NOW)
        self.assertIsNone(again)
        self.assertTrue(stats2["idle"])
        self.live(item("c", "third", time_s="2026-11-24 22:01:00 MST"))
        st2, s3 = tb.beat(st, self.cfg(), now=NOW)
        self.assertEqual(s3["live_turns"], 1)
        self.assertEqual(len(st2["window"]["turns"]), 3)

    def test_partial_line_waits_until_complete(self):
        line = item("p", "partial turn")
        self.live(line[:20])
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual(st["window"]["turns"], [])
        self.assertEqual(st["live"]["offsets"]["day-2026-11-24.jsonl"], 0)
        self.assertIsNone(tb.beat(st, self.cfg(), now=NOW)[0])  # still partial: no commit
        self.live(line[20:])
        st2, s = tb.beat(st, self.cfg(), now=NOW)
        self.assertEqual(s["live_turns"], 1)
        self.assertEqual(st2["window"]["turns"][0]["text"], "partial turn")

    def test_truncated_file_is_reread_without_duplicates(self):
        self.live(item("a", "one") + item("b", "two"))
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        (self.r / "live" / "day-2026-11-24.jsonl").write_text(item("a", "one"))
        st2, _ = tb.beat(st, self.cfg(), now=NOW)
        self.assertEqual(len(st2["window"]["turns"]), 2)

    def test_reconciled_call_id_attached(self):
        self.live(json.dumps({"type": "reconciled", "entry_ids": ["a"], "call_id": "call-xyz"}) + "\n" + item("a", "hi"))
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual(st["window"]["turns"][0]["call_id"], "call-xyz")

    def test_call_file_ingested_once_with_full_turns(self):
        (self.r / "calls" / "call-1.json").write_text(json.dumps({"callId": "call-1", "startedAtMs": NOW * 1000, "turns": [
            {"id": "t1", "speaker": "user", "text": "spoken by Drayden", "atMs": NOW * 1000},
            {"id": "t2", "speaker": "assistant", "text": "spoken by Iris", "atMs": NOW * 1000 + 1000}]}))
        st, s = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual(s["call_turns"], 2)
        self.assertEqual(st["window"]["turns"][0]["side"], "iris")
        self.assertIsNone(tb.beat(st, self.cfg(), now=NOW)[0])

    def test_half_written_call_file_retried(self):
        p = self.r / "calls" / "call-2.json"
        p.write_text('{"callId": "call-2", "turns": [')
        st, s = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual(s["call_turns"], 0)
        p.write_text(json.dumps({"callId": "call-2", "turns": [{"id": "t", "speaker": "user", "text": "ok", "atMs": 1}]}))
        st2, s2 = tb.beat(st, self.cfg(), now=NOW)
        self.assertEqual(s2["call_turns"], 1)

    def test_first_run_skips_old_backlog(self):
        self.write_cfg(backfill_hours_on_first_run=1)
        self.live(item("old", "old turn"))
        p = self.r / "live" / "day-2026-11-24.jsonl"
        os.utime(p, (NOW - 7200, NOW - 7200))
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual(st["window"]["turns"], [])
        self.assertEqual(st["live"]["offsets"]["day-2026-11-24.jsonl"], p.stat().st_size)

    def test_manifest_pointers_after_first_run(self):
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        with open(self.r / "manifest.jsonl", "a") as f:
            f.write(json.dumps({"filename": "raw/call-x.txt", "kind": "final", "bytes": 5}) + "\n")
        st2, s = tb.beat(st, self.cfg(), now=NOW)
        self.assertEqual(s["raw_pointers"], 1)
        self.assertEqual(st2["window"]["raw_transcripts"][0]["filename"], "raw/call-x.txt")

    def test_summaries_read_only_when_changed(self):
        st, s = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual(sorted(s["summaries_changed"]), ["HOT_START.txt", "SUMMARIES.md"])
        self.assertIn("newest summary", st["summaries"][str(self.r / "sum" / "SUMMARIES.md")]["excerpt"])
        self.assertIsNone(tb.beat(st, self.cfg(), now=NOW)[0])
        (self.r / "hot" / "HOT_START.txt").write_text("hot start changed\n")
        st2, s2 = tb.beat(st, self.cfg(), now=NOW)
        self.assertEqual(s2["summaries_changed"], ["HOT_START.txt"])

    def test_big_summaries_tail_is_newest_block(self):
        big = "# S\n" + "".join(f"\n## block {i}\n" + "x" * 3000 + "\n" for i in range(20)) + "\n## final block\nlast words\n"
        (self.r / "sum" / "SUMMARIES.md").write_text(big)
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        e = st["summaries"][str(self.r / "sum" / "SUMMARIES.md")]
        self.assertEqual(e["excerpt_part"], "tail")
        self.assertTrue(e["excerpt"].startswith("## final block"))

    def test_window_bounded_newest_first(self):
        self.write_cfg(window_max_turns=5)
        self.live("".join(item(f"e{i}", f"turn {i}", time_s=f"2026-11-24 22:{i:02d}:00 MST") for i in range(12)))
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual([t["text"] for t in st["window"]["turns"]], [f"turn {i}" for i in (11, 10, 9, 8, 7)])

    def test_per_turn_cap_marks_truncated(self):
        self.write_cfg(window_max_chars_per_turn=10)
        self.live(item("a", "y" * 50))
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertEqual(len(st["window"]["turns"][0]["text"]), 10)
        self.assertTrue(st["window"]["turns"][0]["truncated"])


class TestState(Tree):
    def test_atomic_save_load_and_prev_fallback(self):
        sd = self.r / "state"
        s1 = tb.fresh_state(); s1["beats_committed"] = 1
        tb.save_state(sd, s1)
        s2 = tb.fresh_state(); s2["beats_committed"] = 2
        tb.save_state(sd, s2)
        self.assertEqual(tb.load_state(sd)[0]["beats_committed"], 2)
        (sd / "state.json").write_text('{"version": 1, "beats_comm')  # simulated torn write
        st, src = tb.load_state(sd)
        self.assertEqual((src, st["beats_committed"]), ("state.prev.json", 1))
        self.assertEqual([p.name for p in sd.iterdir() if p.name.startswith(".")], [])

    def test_handoff_snapshot_roundtrip(self):
        self.live(item("a", "hello"))
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        p = self.r / "handoff" / "perception_snapshot.json"
        tb.atomic_write_json(p, tb.build_snapshot(st, self.cfg()))
        snap = tb.read_snapshot(p)
        self.assertTrue(snap["not_wired"])
        self.assertEqual(snap["turns"][0]["text"], "hello")
        self.assertIsNone(tb.read_snapshot(self.r / "none.json"))
        os.utime(p, (time.time() - 1000, time.time() - 1000))
        self.assertIsNone(tb.read_snapshot(p, max_age_seconds=10))


class TestPreemption(Tree):
    def test_sentinel_freezes_and_blocks_beat(self):
        cfg = self.cfg()
        pre = tb.Preemption(lambda: cfg)
        self.assertEqual(pre.poll(), "full")
        (self.r / "run").mkdir()
        (self.r / "run" / "FREEZE").write_text("x")
        self.assertEqual(pre.poll(), "frozen")  # hard stop in the default quiet mode too
        self.live(item("a", "x"))
        with self.assertRaises(tb.Preempted):
            tb.beat(tb.fresh_state(), cfg, pre, now=NOW)
        (self.r / "run" / "FREEZE").unlink()
        clock = [0.0]
        pre2 = tb.Preemption(lambda: cfg, clock=lambda: clock[0])
        pre2.poll()
        self.assertFalse(pre2.is_frozen())

    def test_new_turn_freezes_then_resumes_after_quiet_in_freeze_mode(self):
        self.write_cfg(turn_mode="freeze")
        cfg = self.cfg()
        clock = [100.0]
        pre = tb.Preemption(lambda: cfg, clock=lambda: clock[0])
        self.live(item("a", "before"))
        self.assertEqual(pre.poll(), "full")  # baseline: startup is not a turn
        self.live(item("b", "a turn arrives"))
        self.assertEqual(pre.poll(), "frozen")
        clock[0] += 19.0
        self.assertEqual(pre.poll(), "frozen")  # still inside the 20 s quiet period
        clock[0] += 1.5
        self.assertEqual(pre.poll(), "full")
        self.assertEqual(pre.freezes, 1)

    def test_turn_ping_freezes(self):
        cfg = self.cfg()
        pre = tb.Preemption(lambda: cfg)
        pre.poll()
        tb.ping_turn(cfg)
        self.assertEqual(pre.poll(), "quiet")
        with self.assertRaises(tb.Preempted):
            pre.check()  # a full beat yields to the turn
        pre.hard.check()  # a light beat does not

    def test_freeze_mid_beat_aborts_and_commits_nothing(self):
        self.live("".join(item(f"e{i}", f"turn {i}") for i in range(50)))
        cfg = self.cfg()

        class FreezeAfter:
            def __init__(self, n):
                self.n = n
            def check(self):
                self.n -= 1
                if self.n < 0:
                    raise tb.Preempted("simulated turn")
            def is_frozen(self):
                return self.n < 0

        state = tb.fresh_state()
        snapshot = json.dumps(state)
        with self.assertRaises(tb.Preempted):
            tb.beat(state, cfg, FreezeAfter(10), now=NOW)
        self.assertEqual(json.dumps(state), snapshot)  # caller's state untouched
        st, s = tb.beat(state, cfg, now=NOW)  # after resume: everything, exactly once
        self.assertEqual(s["live_turns"], 50)
        self.assertEqual(len({t["key"] for t in st["window"]["turns"]}), 50)


class TestDaemon(Tree):
    """Real process: short heartbeat, a turn arrives, the loop freezes within a poll, resumes, stops on SIGTERM."""

    def _log(self):
        p = self.r / "logs" / "thinking_box.log"
        return p.read_text() if p.exists() else ""

    def _wait(self, cond, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_process_freeze_resume_hot_reload_and_stop(self):
        self.write_cfg(enabled=True, heartbeat_seconds=0.5, quiet=1.0, turn_mode="freeze")
        self.live(item("a", "first"))
        env = dict(os.environ, THINKING_BOX_CONFIG=str(self.cfgfile))
        p = subprocess.Popen([sys.executable, "-B", str(MOD / "thinking_box.py"), "run"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        try:
            self.assertTrue(self._wait(lambda: "beat 1:" in self._log()), self._log())
            snap = tb.read_snapshot(self.r / "handoff" / "perception_snapshot.json")
            self.assertEqual(snap["turns"][0]["text"], "first")
            time.sleep(1.2)
            self.assertNotIn("beat 2:", self._log())  # idle beats: no commits, no log lines
            t0 = time.time()
            self.live(item("b", "a turn arrives"))
            self.assertTrue(self._wait(lambda: "FREEZE" in self._log(), 3))
            latency = time.time() - t0
            self.assertLess(latency, 1.0)
            self.assertTrue(self._wait(lambda: "RESUME" in self._log(), 5))
            self.assertTrue(self._wait(lambda: "beat 2:" in self._log(), 5))
            log = self._log()
            self.assertLess(log.index("FREEZE"), log.index("beat 2:"))
            self.assertLess(log.index("RESUME"), log.index("beat 2:"))
            out = io.StringIO()
            with redirect_stdout(out):
                tb.cmd_bpm("24", path=self.cfgfile)  # hot-apply, no restart
            self.assertTrue(self._wait(lambda: "BPM changed 120.0 -> 24.0 (heartbeat 2.500s)" in self._log(), 5), self._log())
            self.assertIsNone(p.poll())
        finally:
            p.send_signal(signal.SIGTERM)
            out, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0)
        self.assertEqual((out, err), (b"", b""))  # nothing printed
        self.assertIn("STOP", self._log())
        self.assertFalse((self.r / "run" / "thinking_box.pid").exists())

    def test_toggle_off_while_running_exits(self):
        self.write_cfg(enabled=True, heartbeat_seconds=0.5)
        env = dict(os.environ, THINKING_BOX_CONFIG=str(self.cfgfile))
        p = subprocess.Popen([sys.executable, "-B", str(MOD / "thinking_box.py"), "run"], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        try:
            self.assertTrue(self._wait(lambda: "START" in self._log()))
            self.write_cfg(enabled=False)
            p.wait(timeout=10)
        finally:
            if p.poll() is None:
                p.kill()
        self.assertIn("toggle is OFF: exiting", self._log())


class TestQuietMode(Tree):
    """Drayden, 10:30 PM MST: a turn quiets the box (faint pulse, light work) instead of stopping it."""

    def test_config_turn_mode_and_quiet_rate(self):
        c = self.cfg()
        self.assertEqual((c["turn_mode"], c["quiet_beats_per_minute"]), ("quiet", 6.0))
        self.assertAlmostEqual(c["quiet_heartbeat_seconds"], 10.0)
        self.write_cfg(turn_mode="bogus", quiet_beats_per_minute=99999)
        c = self.cfg()
        self.assertEqual((c["turn_mode"], c["quiet_beats_per_minute"]), ("quiet", tb.BPM_MAX))
        self.assertEqual((tb.DEFAULTS["turn_mode"], tb.DEFAULTS["quiet_beats_per_minute"]), ("quiet", 6.0))

    def test_transitions_full_quiet_full_and_hard_stop(self):
        cfg = self.cfg()
        clock = [0.0]
        pre = tb.Preemption(lambda: cfg, clock=lambda: clock[0])
        self.assertEqual(pre.poll(), "full")
        self.live(item("a", "turn"))
        self.assertEqual(pre.poll(), "quiet")
        self.assertFalse(pre.is_frozen())
        clock[0] += 25
        self.assertEqual(pre.poll(), "full")
        (self.r / "run").mkdir(exist_ok=True)
        (self.r / "run" / "FREEZE").write_text("brake")
        self.assertEqual(pre.poll(), "frozen")
        with self.assertRaises(tb.Preempted):
            pre.hard.check()
        (self.r / "run" / "FREEZE").unlink()
        self.assertEqual(pre.poll(), "full")
        self.assertEqual((pre.quiets, pre.freezes), (1, 1))

    def test_light_beat_does_light_work_only(self):
        self.live(item("a", "before"))
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        summaries_before = json.dumps(st["summaries"], sort_keys=True)
        self.live(item("b", "during the turn", time_s="2026-11-24 22:05:00 MST"))
        (self.r / "hot" / "HOT_START.txt").write_text("changed during the turn\n")
        (self.r / "calls" / "call-9.json").write_text(json.dumps({"callId": "call-9", "turns": [{"id": "t", "speaker": "user", "text": "c", "atMs": 1}]}))
        new, stats = tb.light_beat(st, self.cfg(), now=NOW)
        self.assertEqual(stats["live_turns"], 1)
        self.assertEqual(new["window"]["turns"][0]["text"], "during the turn")
        self.assertEqual(json.dumps(new["summaries"], sort_keys=True), summaries_before)  # no summary reread
        self.assertEqual(new["calls"], st["calls"])  # call files untouched
        self.assertEqual(new["beats_committed"], st["beats_committed"])
        self.assertFalse((self.r / "state").exists())  # light beats never write to disk
        self.assertEqual(st["window"]["turns"][0]["text"], "before")  # input state not mutated
        full, fstats = tb.beat(new, self.cfg(), now=NOW)  # the next full beat catches up the rest
        self.assertEqual((fstats["live_turns"], fstats["call_turns"], fstats["summaries_changed"]), (0, 1, ["HOT_START.txt"]))

    def test_light_beat_idle_and_hard_stop(self):
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.assertIsNone(tb.light_beat(st, self.cfg(), now=NOW)[0])
        self.live(item("a", "x"))

        class Hard:
            def check(self):
                raise tb.Preempted("hard stop")
        with self.assertRaises(tb.Preempted):
            tb.light_beat(st, self.cfg(), Hard(), now=NOW)

    def test_light_beat_budget_yields_and_resumes_exactly_once(self):
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        self.write_cfg(quiet_beat_budget_ms=1, window_max_turns=100000, window_max_total_chars=10 ** 9)
        self.live("".join(item(f"n{i}", f"line {i}") for i in range(20000)))
        new, stats = tb.light_beat(st, self.cfg(), now=NOW)
        self.assertTrue(stats["budget_hit"])
        self.assertLess(stats["live_turns"], 20000)
        rounds = 1
        while True:
            nxt, s2 = tb.light_beat(new, self.cfg(), now=NOW)
            if nxt is None:
                break
            new, rounds = nxt, rounds + 1
        keys = [t["key"] for t in new["window"]["turns"]]
        self.assertEqual((len(keys), len(set(keys))), (20000, 20000))
        self.assertGreater(rounds, 1)

    def test_process_quiet_keeps_faint_beat_then_full_and_freeze_brake(self):
        d = TestDaemon._log
        self.write_cfg(enabled=True, beats_per_minute=120, quiet=3.0, quiet_beats_per_minute=60)
        self.live(item("a", "first"))
        env = dict(os.environ, THINKING_BOX_CONFIG=str(self.cfgfile))
        p = subprocess.Popen([sys.executable, "-B", str(MOD / "thinking_box.py"), "run"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        log = lambda: d(self)
        try:
            self.assertTrue(TestDaemon._wait(self, lambda: "beat 1:" in log()))
            t0 = time.time()
            self.live(item("b", "a turn arrives"))
            self.assertTrue(TestDaemon._wait(self, lambda: "QUIET reason=activity:live" in log(), 3))
            self.assertLess(time.time() - t0, 1.0)
            self.assertTrue(TestDaemon._wait(self, lambda: "light beat:" in log(), 3), log())  # faint pulse, not a stop
            self.live(item("c", "more of the turn"))
            self.assertTrue(TestDaemon._wait(self, lambda: log().count("light beat:") >= 2, 4), log())
            seg = log()[log().index("QUIET"):]
            self.assertNotIn("FREEZE", seg)
            self.assertNotIn("beat 2:", seg.split("FULL")[0])  # no full beat while quiet
            self.assertTrue(TestDaemon._wait(self, lambda: "FULL quiet_for" in log(), 6))
            self.assertTrue(TestDaemon._wait(self, lambda: "persisted quiet-state progress" in log(), 3), log())
            snap = tb.read_snapshot(self.r / "handoff" / "perception_snapshot.json")
            self.assertEqual([t["text"] for t in snap["turns"][:2]], ["more of the turn", "a turn arrives"])
            (self.r / "run" / "FREEZE").write_text("emergency brake")
            self.assertTrue(TestDaemon._wait(self, lambda: "sentinel:FREEZE (hard stop)" in log(), 2))
            n = log().count("light beat:")
            self.live(item("e", "turn while braked"))
            time.sleep(2.5)
            self.assertEqual(log().count("light beat:"), n)  # hard stop: no beats at all
            (self.r / "run" / "FREEZE").unlink()
            self.assertTrue(TestDaemon._wait(self, lambda: "RESUME" in log(), 3))
        finally:
            p.send_signal(signal.SIGTERM)
            out, err = p.communicate(timeout=10)
        self.assertEqual((p.returncode, out, err), (0, b"", b""))


class TestDraydenOnlyTrigger(Tree):
    """Drayden, 10:34 PM MST: only his own voice or messages quiet the box; system messages are shed."""

    def setUp(self):
        super().setUp()
        import sqlite3
        self.db = sqlite3.connect(self.r / "index.db")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, agent_id TEXT, entry_id TEXT, role TEXT, "
                        "timestamp_ms INTEGER, body TEXT, seq INTEGER, in_main_chat INTEGER)")
        self.db.commit()
        self.n = 0

    def tearDown(self):
        self.db.close()
        super().tearDown()

    def row(self, role, body, age_s=0, agent="A", main=0):
        self.n += 1
        self.db.execute("INSERT INTO messages (agent_id, entry_id, role, timestamp_ms, body, seq, in_main_chat) VALUES (?,?,?,?,?,?,?)",
                        (agent, f"t{self.n}{'u' if role == 'user' else 's'}", role, int((time.time() - age_s) * 1000), body, self.n, main))
        self.db.commit()

    def pre(self):
        cfg = self.cfg()
        clock = [0.0]
        p = tb.Preemption(lambda: cfg, clock=lambda: clock[0])
        self.assertEqual(p.poll(), "full")
        return p, clock

    def test_classify_text(self):
        c = tb.classify_text
        self.assertEqual(c("user", "Build the thinking box"), "drayden")
        self.assertEqual(c("user", 'You got cut off. What the user said on the call: "hello"'), "drayden")
        self.assertEqual(c("assistant", "Here is the result"), "iris")
        for noise in ("The call ended. The caller hung up.", "[inbound] New message on a channel", "<system_reminder>x",
                      "Background task finished: report ready", "Routine wake: daily digest", "Search results for X",
                      "x [GROK_BOT_HIDDEN_PROMPT] y"):
            self.assertEqual(c("user", noise), "system", noise)
        self.assertEqual(c(None, "who said this"), "unknown")
        self.assertEqual(c("user", "   "), "unknown")
        self.assertEqual(tb.classify_live({"role": "user", "kind": "end", "text": "anything"}), "system")

    def test_live_lines_only_drayden_triggers(self):
        pre, clock = self.pre()
        self.live(item("r1", "Iris reply", role="assistant", kind="reply"))
        self.assertEqual(pre.poll(), "full")
        self.live(item("e1", "The call ended.", kind="end"))
        self.assertEqual(pre.poll(), "full")
        self.live(json.dumps({"type": "reconciled", "entry_ids": ["r1"], "call_id": "c"}) + "\n")
        self.assertEqual(pre.poll(), "full")
        self.live(item("u1", "Drayden asks something"))
        self.assertEqual(pre.poll(), "quiet")
        self.assertIn("activity:live", pre.last_reason)
        self.assertEqual(pre.shed_count(), 1)

    def test_index_rows_only_drayden_triggers(self):
        pre, clock = self.pre()
        self.row("assistant", "Iris answered")
        self.assertEqual(pre.poll(), "full")
        self.row("user", "Background task finished: inventory done")
        self.assertEqual(pre.poll(), "full")
        self.row("user", "Drayden typed this", agent="OTHER")
        self.assertEqual(pre.poll(), "full")
        self.row("user", "re-indexed old message", age_s=3600)
        self.assertEqual(pre.poll(), "full")
        self.row("user", "Drayden's own message", main=1)
        self.assertEqual(pre.poll(), "quiet")
        self.assertIn("activity:index", pre.last_reason)
        self.assertEqual(pre.shed_count(), 1)

    def test_same_relay_in_index_then_live_counts_once(self):
        pre, clock = self.pre()
        self.row("user", "a relay")  # entry id t1u
        self.assertEqual(pre.poll(), "quiet")
        clock[0] += 25
        self.assertEqual(pre.poll(), "full")
        self.live(item("t1u", "a relay"))  # the voice monitor writes it ~10 s later
        self.assertEqual(pre.poll(), "full")
        self.assertEqual(pre.quiets, 1)

    def test_new_call_file_and_summary_writes_do_not_trigger(self):
        pre, clock = self.pre()
        (self.r / "calls" / "call-z.json").write_text("{}")
        (self.r / "hot" / "HOT_START.txt").write_text("changed")
        self.assertEqual(pre.poll(), "full")

    def test_ingest_sheds_system_keeps_iris_and_counts(self):
        self.live(item("u", "Drayden relay") + item("i", "Iris reply", role="assistant", kind="reply")
                  + item("e", "The call ended.", kind="end") + item("b", "[inbound] routine wake"))
        (self.r / "calls" / "call-1.json").write_text(json.dumps({"callId": "call-1", "turns": [
            {"id": "a", "speaker": "user", "text": "spoken", "atMs": 1}, {"id": "b", "speaker": "assistant", "text": "said", "atMs": 2},
            {"id": "c", "speaker": "system", "text": "tool output", "atMs": 3}]}))
        st, _ = tb.beat(tb.fresh_state(), self.cfg(), now=NOW)
        texts = {t["text"] for t in st["window"]["turns"]}
        self.assertEqual(texts, {"Drayden relay", "Iris reply", "spoken", "said"})
        self.assertEqual(st["ingested"], {"drayden": 2, "iris": 2, "system_shed": 3, "unknown_shed": 0})
        self.assertEqual({t["side"] for t in st["window"]["turns"]} - {"iris", "drayden"}, {"drayden (relayed by the call agent)"})


def turn(key, text, t, side="drayden", call_id=None):
    return {"key": key, "source": "live-capture", "file": "f", "call_id": call_id, "t": t, "time": tb._fmt(t),
            "side": side, "kind": "relay", "text": text, "truncated": False}


TCFG = {"triage_budget_ms": 500.0, "triage_focus_turns": 2, "triage_thread_terms": 8, "triage_top_n": 5}


def tstate(turns, summaries=None):
    st = tb.fresh_state()
    st["window"]["turns"] = sorted(turns, key=lambda t: -t["t"])
    st["summaries"] = summaries or {}
    return st


class TestTriage(unittest.TestCase):
    """Drayden, 10:49 PM MST: relevance triage, no model calls."""

    def base(self):
        return [turn("a", "the garden tomatoes need watering every morning", NOW - 7200),
                turn("b", "heartbeat budget for the thinking box quiet mode tuning", NOW - 3600, call_id="call-8d6121ae-xx"),
                turn("c", "grocery list milk eggs bread", NOW - 1800),
                turn("d", "tune the thinking box heartbeat budget again", NOW - 60),
                turn("e", "thinking box heartbeat quiet budget please", NOW - 30, call_id="call-8d6121ae-xx")]

    def test_ranks_on_thread_and_explains(self):
        r = tri.Triage().run(tstate(self.base()), TCFG, now=NOW)
        self.assertEqual(r["focus_refs"], ["turn:e", "turn:d"])
        self.assertTrue({"heartbeat", "budget", "thinking", "box"} <= set(r["thread_terms"]))
        self.assertEqual(r["relevant"][0]["ref"], "turn:b")
        self.assertIn("terms:", r["relevant"][0]["why"])
        self.assertIn("same call 8d6121ae", r["relevant"][0]["why"])
        refs = [x["ref"] for x in r["relevant"]]
        self.assertNotIn("turn:c", refs)
        for k in ("relevant", "thread_terms", "scored_at", "ms"):
            self.assertIn(k, r)

    def test_recency_decay(self):
        turns = [turn("old", "solar panel inverter wiring", NOW - 5 * 86400), turn("new", "solar panel inverter wiring", NOW - 600),
                 turn("f2", "solar panel inverter question", NOW - 20), turn("f1", "solar inverter wiring now", NOW - 10)]
        r = tri.Triage().run(tstate(turns), TCFG, now=NOW)
        sc = {x["ref"]: x["score"] for x in r["relevant"]}
        self.assertGreater(sc["turn:new"], sc["turn:old"])

    def test_summary_sections_and_header_bonus(self):
        summ = {"/x/S.md": {"name": "S.md", "mtime_ns": int((NOW - 3600) * 1e9), "sha256": "1",
                            "excerpt": "# S\n## Heartbeat budget\nnotes about pacing\n## Garden\ntomatoes and beans\n"}}
        r = tri.Triage().run(tstate(self.base(), summ), TCFG, now=NOW)
        hit = [x for x in r["relevant"] if x["ref"].startswith("sum:S.md")]
        self.assertTrue(hit)
        self.assertIn("header match", hit[0]["why"])
        self.assertIn("Heartbeat budget", hit[0]["label"])

    def test_dirty_flag_and_incremental_cache(self):
        T = tri.Triage()
        st = tstate(self.base())
        self.assertTrue(T.dirty(st))
        T.run(st, TCFG, now=NOW)
        self.assertFalse(T.dirty(st))
        n = len(T.cache)
        st2 = tstate(self.base() + [turn("f", "thinking box heartbeat check", NOW)])
        self.assertTrue(T.dirty(st2))
        calls = []
        orig = tri.tokens
        tri.tokens = lambda text: calls.append(text) or orig(text)
        try:
            T.run(st2, TCFG, now=NOW)
        finally:
            tri.tokens = orig
        self.assertEqual([c for c in calls if c], ["thinking box heartbeat check"])  # only the new item tokenised
        self.assertEqual(len(T.cache), n + 1)

    def test_budget_abort_keeps_cache_and_stays_dirty(self):
        T = tri.Triage()
        st = tstate(self.base())
        ticks = iter(range(1000))
        with self.assertRaises(tri.Aborted):
            T.run(st, dict(TCFG, triage_budget_ms=2.5), now=NOW, clock=lambda: next(ticks) / 1000.0)
        self.assertTrue(T.dirty(st))
        self.assertGreater(len(T.cache), 0)
        self.assertIsNone(T.result)

    def test_aborts_on_drayden_trigger(self):
        class G:
            def check(self):
                raise tb.Preempted("turn")
        T = tri.Triage()
        with self.assertRaises(tri.Aborted):
            T.run(tstate(self.base()), TCFG, G(), now=NOW)
        self.assertIsNone(T.result)

    def test_uses_cognitive_arch_pure_functions_without_touching_its_toggle(self):
        self.assertIsNotNone(tri.ACT)
        cfgp = _PR / "config" / "cognitive_arch.json"
        before = cfgp.read_bytes()
        tri.Triage().run(tstate(self.base()), TCFG, now=NOW)
        self.assertEqual(cfgp.read_bytes(), before)
        self.assertFalse(json.loads(before)["cognitive_arch"]["enabled"])


class TestBudget(unittest.TestCase):
    """Drayden, 10:51 PM MST: thinking budget, ready but unused."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name) / "budget.json"
        self.now = [tb.datetime(2026, 11, 24, 22, 10, tzinfo=tb.MST).timestamp()]
        self.lim = dict(bud.DEFAULTS)

    def tearDown(self):
        self.tmp.cleanup()

    def b(self):
        return bud.Budget(self.p, lambda: dict(self.lim), clock=lambda: self.now[0])

    def test_calls_per_minute_sliding_window_trips_breaker(self):
        b = self.b()
        self.assertTrue(b.request(100)["allowed"])
        self.now[0] += 20
        self.assertTrue(b.request(100)["allowed"])
        self.now[0] += 20
        r = b.request(100)
        self.assertFalse(r["allowed"])
        self.assertIn("calls per minute", r["reason"])
        self.assertEqual(b.status()["breaker"]["state"], "OPEN")

    def test_window_slides_without_tripping(self):
        b = self.b()
        b.request(10); self.now[0] += 31; b.request(10); self.now[0] += 30
        self.assertTrue(b.request(10)["allowed"])  # the first call is now older than 60 s

    def test_token_budget_and_hourly_reset(self):
        self.lim["model_calls_per_minute"] = 100
        b = self.b()
        self.assertTrue(b.request(9000)["allowed"])
        r = b.request(2000)
        self.assertFalse(r["allowed"])
        self.assertIn("tokens per hour", r["reason"])
        b.reset_breaker()
        self.now[0] = tb.datetime(2026, 11, 24, 23, 0, 1, tzinfo=tb.MST).timestamp()  # top of the next hour
        st = b.status()
        self.assertEqual((st["tokens_used_this_hour"], st["breaker"]["state"]), (0, "CLOSED"))
        self.assertTrue(b.request(9000)["allowed"])

    def test_record_trues_up_and_can_trip(self):
        self.lim["model_calls_per_minute"] = 100
        b = self.b()
        t = b.request(1000)["ticket"]
        self.assertEqual(b.record(400, t)["tokens_used"], 400)
        t2 = b.request(1000)["ticket"]
        out = b.record(20000, t2)
        self.assertTrue(out["breaker_open"])
        self.assertFalse(b.request(1)["allowed"])

    def test_breaker_auto_reset_after_quiet_and_attempts_extend_it(self):
        b = self.b()
        b.request(1); b.request(1); b.request(1)  # third trips
        self.now[0] += 9 * 60
        self.assertIn("breaker open", b.request(1)["reason"])  # attempt at 9 min restarts the quiet timer
        self.now[0] += 9 * 60
        self.assertEqual(b.status()["breaker"]["state"], "OPEN")  # only 9 min since that attempt
        self.now[0] += 61
        self.assertEqual(b.status()["breaker"]["state"], "CLOSED")
        self.assertTrue(b.request(1)["allowed"])

    def test_hot_reloaded_limits(self):
        b = self.b()
        b.request(1); b.request(1)
        self.lim["model_calls_per_minute"] = 3
        self.assertTrue(b.request(1)["allowed"])

    def test_persistence_survives_restart_and_torn_write(self):
        b = self.b()
        b.request(500); b.request(500); b.request(500)  # trips
        b2 = self.b()  # a restart
        st = b2.status()
        self.assertEqual((st["breaker"]["state"], st["tokens_used_this_hour"], st["calls_last_60s"]), ("OPEN", 1000, 2))
        self.p.write_text('{"version": 1, "cal')  # torn write falls back to .prev
        self.assertEqual(self.b().status()["breaker"]["state"], "OPEN")

    def test_clamps(self):
        self.assertEqual(bud.limits_from({"model_calls_per_minute": -5, "tokens_per_hour": "x", "breaker_reset_minutes": 99999}),
                         {"model_calls_per_minute": 0, "tokens_per_hour": 10000, "breaker_reset_minutes": 1440.0,
                          "dollars_per_day": 1.0})

    def test_knobs_write_config_and_status_shows_budget(self):
        with tempfile.TemporaryDirectory() as d:
            cfgf = Path(d) / "cfg.json"
            cfgf.write_text(json.dumps({"thinking_box": {"enabled": False, "beats_per_minute": 66,
                                                         "paths": {"state_dir": d + "/state", "log_dir": d + "/logs"}}}))
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(tb.cmd_budget(["calls", "3"], path=cfgf), 0)
                self.assertEqual(tb.cmd_budget(["tokens", "20000"], path=cfgf), 0)
                self.assertEqual(tb.cmd_budget(["breaker", "5"], path=cfgf), 0)
                self.assertEqual(tb.cmd_budget(["breaker", "reset"], path=cfgf), 0)
                self.assertEqual(tb.cmd_budget([], path=cfgf), 0)
            raw = json.loads(cfgf.read_text())["thinking_box"]
            self.assertEqual((raw["model_calls_per_minute"], raw["tokens_per_hour"], raw["breaker_reset_minutes"]), (3, 20000, 5.0))
            self.assertEqual(raw["beats_per_minute"], 66)
            self.assertIn('"tokens_per_hour": 20000', out.getvalue())
            with redirect_stderr(io.StringIO()):
                self.assertEqual(tb.cmd_budget(["calls", "lots"], path=cfgf), 2)


class TestDaemonTriage(Tree):
    def test_snapshot_carries_triage_and_budget_and_reruns_on_change(self):
        self.write_cfg(enabled=True, beats_per_minute=1800, quiet=0.5, triage_focus_turns=2)
        self.live(item("a", "solar inverter wiring plan", time_s="2026-11-24 21:00:00 MST")
                  + item("b", "grocery milk eggs", time_s="2026-11-24 21:10:00 MST")
                  + item("c", "check the solar inverter wiring", role="assistant", kind="reply", time_s="2026-11-24 21:20:00 MST")
                  + item("d", "solar inverter wiring question", time_s="2026-11-24 21:30:00 MST"))
        env = dict(os.environ, THINKING_BOX_CONFIG=str(self.cfgfile))
        p = subprocess.Popen([sys.executable, "-B", str(MOD / "thinking_box.py"), "run"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        log = lambda: TestDaemon._log(self)
        snapf = self.r / "handoff" / "perception_snapshot.json"
        try:
            self.assertTrue(TestDaemon._wait(self, lambda: "triage 1:" in log(), 10), log())
            snap = tb.read_snapshot(snapf)
            self.assertEqual(snap["triage"]["relevant"][0]["ref"], "turn:live:a")
            self.assertIn("solar", snap["triage"]["thread_terms"])
            self.assertEqual(snap["budget"]["breaker"]["state"], "CLOSED")
            self.assertEqual(snap["budget"]["limits"], {"model_calls_per_minute": 2, "tokens_per_hour": 10000,
                                                        "breaker_reset_minutes": 10.0, "dollars_per_day": 1.0})
            self.assertEqual(snap["thoughts"], [])  # model_enabled is off in this test: no THOUGHT calls
            time.sleep(1.0)
            self.assertNotIn("triage 2:", log())  # nothing changed: no recompute at 30 beats/s
            self.live(item("e", "grocery milk eggs bread again", time_s="2026-11-24 21:40:00 MST"))
            self.assertTrue(TestDaemon._wait(self, lambda: "triage 2:" in log(), 10), log())
            seg = log()[log().index("QUIET"):log().index("triage 2:")]
            self.assertIn("FULL", seg)  # triage waited for the full state
            snap = tb.read_snapshot(snapf)
            self.assertIn("grocery", snap["triage"]["thread_terms"])
        finally:
            p.send_signal(signal.SIGTERM)
            out, err = p.communicate(timeout=10)
        self.assertEqual((p.returncode, out, err), (0, b"", b""))


KEY = "xai-TESTKEY-not-real-0123456789"
MCFG = {"model_name": "grok-4.3", "model_max_tokens": 150, "model_timeout_seconds": 5.0,
        "price_in_per_million": 1.25, "price_out_per_million": 2.5}
ITEMS = [{"ref": "turn:x", "label": "22:00 drayden relay", "text": "heartbeat budget, call me at 602-555-1234 or a@example.com"}]


class FakePost:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, payload, timeout):
        self.calls.append({"url": url, "auth": headers.get("Authorization"), "payload": json.loads(json.dumps(payload)), "timeout": timeout})
        r = self.responses.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r


def ok_resp(text="A quiet thought.", pin=120, pout=30):
    return 200, {"model": "grok-4.3", "choices": [{"message": {"content": text}}],
                 "usage": {"prompt_tokens": pin, "completion_tokens": pout}}


class TestModelClient(unittest.TestCase):
    """Drayden, 10:58 PM MST: THOUGHT calls through the budget; mocked HTTP only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.lim = dict(bud.DEFAULTS)
        self.now = [tb.datetime(2026, 11, 24, 22, 10, tzinfo=tb.MST).timestamp()]
        self.b = bud.Budget(self.d / "budget.json", lambda: dict(self.lim), clock=lambda: self.now[0])
        self.sp = self.d / "model_client.json"

    def tearDown(self):
        self.tmp.cleanup()

    def think(self, post, env=None):
        return mc.think(ITEMS, ["heartbeat", "budget"], MCFG, self.b, post=post,
                        env={"XAI_API_KEY": KEY} if env is None else env, state_path=self.sp)

    def no_key_anywhere(self, *objs):
        for o in objs:
            self.assertNotIn(KEY, json.dumps(o))
        for f in self.d.iterdir():
            self.assertNotIn(KEY, f.read_text(errors="replace"), f.name)

    def test_success_thought_cost_and_budget(self):
        post = FakePost(ok_resp())
        out = self.think(post)
        self.assertTrue(out["ok"])
        self.assertEqual((out["text"], out["tokens_in"], out["tokens_out"], out["status"]), ("A quiet thought.", 120, 30, 200))
        self.assertAlmostEqual(out["cost_usd"], 120 * 1.25e-6 + 30 * 2.5e-6)
        c = post.calls[0]
        self.assertEqual((c["url"], c["payload"]["model"], c["payload"]["max_tokens"], c["payload"]["reasoning_effort"]),
                         ("https://api.x.ai/v1/chat/completions", "grok-4.3", 150, "none"))
        self.assertEqual(c["auth"], "Bearer " + KEY)
        user = c["payload"]["messages"][1]["content"]
        self.assertIn("heartbeat budget", user)
        self.assertNotIn("602-555-1234", user)
        self.assertNotIn("a@example.com", user)
        st = self.b.status()
        self.assertEqual(st["tokens_used_this_hour"], 150)
        self.assertAlmostEqual(st["dollars_spent_today"], out["cost_usd"], places=8)
        self.no_key_anywhere(out, st)

    def test_reasoning_field_rejected_then_retried_without(self):
        post = FakePost(mc.HttpError(400, '{"error": "unknown parameter reasoning_effort"}'), ok_resp())
        out = self.think(post)
        self.assertTrue(out["ok"])
        self.assertNotIn("reasoning_effort", post.calls[1]["payload"])
        self.assertIn("rejected", out["reasoning"])
        self.assertIn("rejected", json.loads(self.sp.read_text())["reasoning"])

    def test_timeout_trips_breaker_and_never_raises(self):
        out = self.think(FakePost(TimeoutError("timed out")))
        self.assertFalse(out["ok"])
        self.assertEqual(out["stage"], "transport")
        st = self.b.status()
        self.assertEqual(st["breaker"]["state"], "OPEN")
        self.assertIn("TimeoutError", st["breaker"]["reason"])
        self.assertEqual(st["dollars_spent_today"], 0.0)
        self.no_key_anywhere(out, st)

    def test_http_error_trips_breaker(self):
        out = self.think(FakePost(mc.HttpError(500, "server error")))
        self.assertEqual((out["ok"], out["status"]), (False, 500))
        self.assertEqual(self.b.status()["breaker"]["state"], "OPEN")
        self.assertFalse(self.think(FakePost())["ok"])  # breaker open: no HTTP call at all

    def test_no_key_no_call(self):
        post = FakePost()
        out = self.think(post, env={})
        self.assertEqual((out["ok"], out["stage"], post.calls), (False, "key", []))
        self.assertEqual(self.b.status()["breaker"]["state"], "OPEN")

    def test_budget_denial_means_no_http(self):
        self.lim["tokens_per_hour"] = 50
        post = FakePost()
        out = self.think(post)
        self.assertEqual((out["ok"], out["stage"], post.calls), (False, "budget", []))

    def test_dollar_cap_and_daily_reset(self):
        self.lim.update(model_calls_per_minute=100, tokens_per_hour=10 ** 7, dollars_per_day=0.0008)
        self.assertTrue(self.think(FakePost(ok_resp()))["ok"])  # ~$0.000225
        out = self.think(FakePost(ok_resp()))
        self.assertEqual(out["stage"], "budget")
        self.assertIn("dollars per day", out["error"])
        self.b.reset_breaker()
        self.now[0] = tb.datetime(2026, 11, 25, 0, 0, 5, tzinfo=tb.MST).timestamp()  # MST midnight
        self.assertEqual(self.b.status()["dollars_spent_today"], 0.0)
        self.assertTrue(self.think(FakePost(ok_resp()))["ok"])

    def test_actual_spend_persists_across_restart(self):
        self.lim.update(model_calls_per_minute=100)
        out = self.think(FakePost(ok_resp(pin=1000, pout=100)))
        b2 = bud.Budget(self.d / "budget.json", lambda: dict(self.lim), clock=lambda: self.now[0])
        self.assertAlmostEqual(b2.status()["dollars_spent_today"], out["cost_usd"], places=8)


class TestBoxThoughts(Tree):
    def box(self, model_enabled=True):
        self.write_cfg(enabled=True, model_enabled=model_enabled, triage_focus_turns=1)
        b = tb.Box(self.cfgfile)
        b.triage.result = {"relevant": [{"ref": "turn:a", "label": "L", "score": 1.0, "why": "w"}], "thread_terms": ["x"]}
        b.triage.texts = {"turn:a": "text a"}
        return b

    def run_fake(self, b, fake):
        orig = mc.think
        mc.think = fake
        try:
            started = b.maybe_think()
            if started:
                b._model_thread.join(5)
            return started
        finally:
            mc.think = orig

    def test_fires_only_on_new_marked_items_and_writes_thought(self):
        b = self.box()
        seen = []
        fake = lambda items, terms, cfg, budget, state_path=None: seen.append([i["ref"] for i in items]) or {
            "ok": True, "status": 200, "latency_s": 0.5, "tokens_in": 10, "tokens_out": 5, "cost_usd": 0.00002,
            "text": "thought one", "model": "grok-4.3", "reasoning": "sent", "items": [i["ref"] for i in items]}
        self.assertTrue(self.run_fake(b, fake))
        b.drain_thoughts()
        self.assertFalse(self.run_fake(b, fake))  # same marked items: no second call
        self.assertEqual(seen, [["turn:a"]])
        snap = tb.read_snapshot(self.r / "handoff" / "perception_snapshot.json")
        th = snap["thoughts"][0]
        self.assertEqual((th["role"], th["source"], th["text"], th["tokens_in"], th["cost_usd"]), ("thought", "model", "thought one", 10, 0.00002))
        self.assertNotIn("thought one", [t["text"] for t in snap["turns"]])  # never a turn or a reply
        b.triage.result["relevant"].append({"ref": "turn:b", "label": "L2", "score": 0.5, "why": "w"})
        self.assertTrue(self.run_fake(b, fake))
        self.assertEqual(seen[-1], ["turn:b"])  # only the NEW item is sent

    def test_model_off_never_calls(self):
        b = self.box(model_enabled=False)
        self.assertFalse(self.run_fake(b, lambda *a, **k: self.fail("called")))

    def test_failed_call_is_logged_not_raised(self):
        b = self.box()
        self.assertTrue(self.run_fake(b, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))))
        b.drain_thoughts()
        self.assertIn("THOUGHT not made (wrapper)", TestDaemon._log(self))
        self.assertEqual(b.budget.status()["breaker"]["state"], "OPEN")


class TestContemplationFocus(Tree):
    """Contemplation focus (Drayden, 2026-11-24 11:08 PM MST): pinned question, builds on earlier thoughts."""
    def setUp(self):
        super().setUp()
        self.write_cfg(enabled=True, model_enabled=True, triage_focus_turns=1)
        self.cfg = tb.load_config(self.cfgfile)

    def test_focus_pins_calls_builds_and_clears(self):
        self.assertEqual(tb.cmd_focus(["Rest or absence?", "--minutes", "6", "--every", "30", "--max", "2"], self.cfg), 0)
        b = tb.Box(self.cfgfile)
        b.triage.result = {"relevant": [{"ref": "turn:a", "label": "L", "score": 1.0, "why": "w"}], "thread_terms": ["x"]}
        prompts = []

        def fake(items, terms, cfg, budget, state_path=None, messages=None, max_tokens=None):
            prompts.append(messages[1]["content"])
            return {"ok": True, "status": 200, "latency_s": 0.4, "tokens_in": 50, "tokens_out": 30, "cost_usd": 0.0001,
                    "text": f"I wonder, thought {len(prompts)}.", "model": "grok-4.3", "reasoning": "sent", "items": ["focus:pinned"]}
        orig = mc.think
        mc.think = fake
        try:
            self.assertTrue(b.maybe_contemplate())
            self.assertFalse(b.maybe_think(force=True))  # regular THOUGHTs wait while the window is open
            b._model_thread.join(5)
            b.drain_thoughts()
            snap = tb.read_snapshot(self.r / "handoff" / "perception_snapshot.json")
            self.assertEqual(snap["thoughts"][0]["kind"], "contemplation")
            self.assertNotIn("I wonder", " ".join(t["text"] for t in snap["turns"]))
            self.assertFalse(b.maybe_contemplate())  # interval not reached
            b._focus_next = 0.0
            self.assertTrue(b.maybe_contemplate())
            b._model_thread.join(5)
            b.drain_thoughts()
        finally:
            mc.think = orig
        self.assertIn("Rest or absence?", prompts[0])
        self.assertIn("I wonder, thought 1.", prompts[1])  # second prompt carries the first thought
        f = json.loads((self.r / "run" / "FOCUS.json").read_text()) if (self.r / "run" / "FOCUS.json").exists() else json.loads(tb.focus_path(b.cfg).read_text())
        self.assertEqual((f["status"], len(f["thoughts"]), f["end_reason"]), ("done", 2, "max thoughts reached"))

    def test_pinned_item_in_snapshot_and_clear(self):
        self.write_cfg(enabled=True, model_enabled=False, triage_focus_turns=1)  # load the focus only, no call
        tb.cmd_focus(["Q?"], self.cfg)
        b = tb.Box(self.cfgfile)
        orig = mc.think
        mc.think = lambda *a, **k: self.fail("model called")
        try:
            self.assertFalse(b.maybe_contemplate())
        finally:
            mc.think = orig
        snap = json.loads(tb.snapshot_path(b.cfg).read_text())
        self.assertEqual(snap["triage"]["relevant"][0]["ref"], "focus:pinned")
        tb.cmd_focus(["clear"], self.cfg)
        self.assertEqual(json.loads(tb.focus_path(b.cfg).read_text())["status"], "done")

    def test_contemplation_messages(self):
        m = mc.build_contemplation_messages("Q?", [{"time": "t1", "text": "first"}], "ctx")
        self.assertIn("first person", m[0]["content"])
        self.assertIn("uncertain", m[0]["content"])
        self.assertIn("1. (t1) first", m[1]["content"])


class TestSummaryAge(unittest.TestCase):
    """Stale-summary fix (2026-11-24 11:06 PM MST): write stamps, separate decay, supersede, ages in the prompt."""
    CFG = dict(triage_top_n=20, triage_budget_ms=500.0, triage_focus_turns=1, triage_thread_terms=12,
               triage_turn_half_life_hours=6.0, triage_turn_age_floor=0.35, triage_summary_half_life_hours=2.0,
               triage_summary_age_floor=0.10, triage_supersede_min_terms=2, triage_supersede_factor=0.5)

    def _state(self, now, sum_text, mtime, turns):
        tt = [{"key": f"k{i}", "text": tx, "t": now - age, "time": "t", "side": "drayden", "kind": "voice"}
              for i, (tx, age) in enumerate(turns)]
        return {"window": {"turns": tt}, "summaries": {"/x/where_we_are.md": {
            "name": "where_we_are.md", "excerpt": sum_text, "mtime_ns": int(mtime * 1e9), "sha256": "h"}}}

    def test_stamps_parsed_and_mtime_fallback_labelled(self):
        ws = tri.WS
        now = time.time()
        text = ("## WHERE\n" + ws.file_stamp("c.py", scope="partial: head", now=now - 600) + "\n"
                "### Open threads\n" + ws.section_stamp(now=now - 600) + "\n- garden irrigation valve pending\n"
                "### Design decisions\n- garden irrigation design kept\n")
        secs = tri.summary_sections_aged({"name": "w", "excerpt": text})
        by = {x["header"]: x for x in secs}
        self.assertEqual(by["Open threads"]["src"], "section stamp")
        self.assertAlmostEqual(by["Open threads"]["written"], int(now - 600), delta=1.5)
        self.assertIsNone(by["Design decisions"]["written"])
        self.assertIn("mtime", by["Design decisions"]["src"])
        self.assertNotIn("Last written", by["Open threads"]["body"])  # stamp lines are not content or headers
        whole = tri.summary_sections_aged({"name": "h", "excerpt": "# T\n" + ws.file_stamp("b.py", prefix="# ") + "\n## A\n- x y z\n"})
        self.assertEqual(whole[-1]["src"], "file stamp")

    def test_summaries_decay_faster_than_turns(self):
        now = time.time()
        body = "garden irrigation valve schedule pending repair notes"
        st = self._state(now, "## S\n- " + body + "\n", now - 4 * 3600,
                         [("garden irrigation valve schedule talk", 0), (body, 4 * 3600)])
        cfg = dict(self.CFG, triage_supersede_min_terms=0)
        r = tri.Triage().run(st, cfg, now=now)
        sc = {x["kind"]: x["score"] for x in r["relevant"]}
        self.assertGreater(sc["turn"], sc["summary"] * 2)  # same text, same age: the summary is penalised harder
        s = [x for x in r["relevant"] if x["kind"] == "summary"][0]
        self.assertIn("file mtime", s["age_src"])
        self.assertAlmostEqual(s["age_s"], 4 * 3600, delta=2)

    def test_half_life_knob_changes_score(self):
        now = time.time()
        st = self._state(now, "## S\n- garden irrigation valve schedule pending repair\n", now - 3 * 3600,
                         [("garden irrigation valve schedule today", 0)])
        a = tri.Triage().run(st, dict(self.CFG, triage_summary_half_life_hours=1.0), now=now)["relevant"][0]["score"]
        b = tri.Triage().run(st, dict(self.CFG, triage_summary_half_life_hours=24.0), now=now)["relevant"][0]["score"]
        self.assertLess(a, b)

    def test_supersede_ranks_old_summary_below_newer_turns(self):
        now = time.time()
        st = self._state(now, "## Garden irrigation valve\n- garden irrigation valve broken, plan repair schedule soon\n",
                         now - 600,
                         [("garden irrigation valve fixed now", 0), ("garden irrigation valve fixed yesterday", 120)])
        r = tri.Triage().run(st, dict(self.CFG, triage_summary_age_floor=1.0, triage_turn_age_floor=1.0), now=now)
        ranks = [x["kind"] for x in r["relevant"]]
        self.assertEqual(ranks, ["turn", "summary"])
        self.assertIn("superseded by", r["relevant"][1]["why"])
        off = tri.Triage().run(st, dict(self.CFG, triage_summary_age_floor=1.0, triage_turn_age_floor=1.0,
                                        triage_supersede_min_terms=0), now=now)
        self.assertNotIn("superseded", " ".join(x["why"] for x in off["relevant"]))

    def test_prompt_carries_ages_and_outdated_instruction(self):
        m = mc.build_messages(["x"], [{"label": "S", "text": "a", "kind": "summary", "age_s": 3.6 * 3600, "age_src": "section stamp"},
                                      {"label": "M", "text": "b", "kind": "summary", "age_s": 7200, "age_src": "file mtime (no stamp)"},
                                      {"label": "T", "text": "c", "kind": "turn", "age_s": 300}])
        self.assertIn("(written 3.6 h ago)", m[1]["content"])
        self.assertIn("by file date, may be older", m[1]["content"])
        self.assertIn("(said 5 min ago)", m[1]["content"])
        self.assertIn("may be outdated", m[0]["content"])

    def test_knobs_clamped_and_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            p.write_text(json.dumps({"thinking_box": {"triage_summary_half_life_hours": -5, "triage_supersede_factor": 9}}))
            c = tb.load_config(p)
            self.assertEqual((c["triage_summary_half_life_hours"], c["triage_supersede_factor"]), (0.05, 1.0))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(tb.cmd_halflife(["summary", "3"], p), 0)
            self.assertEqual(tb.load_config(p)["triage_summary_half_life_hours"], 3.0)


class TestNoNetwork(unittest.TestCase):
    def test_no_network_or_model_imports(self):
        # model_client.py (10:58 PM MST) is the ONLY module allowed to reach the network
        for f in ("thinking_box.py", "triage.py", "budget.py", "tbox.py", "solo_window.py"):
            self._check(MOD / f)
        src = (MOD / "model_client.py").read_text()
        self.assertNotIn("print(", src)
        self.assertNotIn("import logging", src)
        self.assertNotIn(".iris", src)  # the key comes only from the process environment; no key file

    def _check(self, path):
        tree = ast.parse(path.read_text())
        mods = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                mods |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mods.add((n.module or "").split(".")[0])
        banned = {"socket", "urllib", "http", "requests", "httpx", "aiohttp", "ssl", "openai", "xai_sdk", "websocket", "websockets"}
        self.assertEqual(mods & banned, set(), path.name)
        self.assertNotIn("xai_api_key", path.read_text())  # no key file is ever opened


import contemplation_walk as cw  # noqa: E402


class TestContemplationBeatLoop(Tree):
    """Post-call contemplation through the beat loop (Drayden, call cab8967e, 2026-11-25 1:22 AM MST):
    the close-out's JOURNAL text is walked one unit per beat and handed back byte-identical."""
    TEXT = ("## 2026-11-25, about 2 AM (after call cab8967e)\n\nThe call went live mid-stream. I noticed the room first. "
            "Then the beat, fast and even!  Did it change what I paid attention to? Maybe.\n\n- A list line. \"Quoted.\" end\n"
            "Last line without a stop")

    def _cfg(self, **kw):
        kw.setdefault("contemplation_via_beat_loop", True)
        self.write_cfg(enabled=True, contemplation_trace_dir=str(self.r / "beats"), **kw)
        return tb.load_config(self.cfgfile)

    def test_split_units_round_trip(self):
        for t in ("", "a", self.TEXT, "Mr. X.  Y\n\n\n", "ünïcode — dash. next\r\nline"):
            u = cw.split_units(t)
            self.assertEqual("".join(u), t)
        u = cw.split_units(self.TEXT)
        self.assertIn("I noticed the room first. ", u)
        self.assertEqual(u[-1], "Last line without a stop")

    def test_config_defaults_and_clamps(self):
        self.write_cfg(enabled=True)
        c = tb.load_config(self.cfgfile)
        self.assertFalse(c["contemplation_via_beat_loop"])
        self.assertEqual((c["contemplation_beats_per_minute"], c["contemplation_beats_per_unit"]), (3600.0, 1))
        self.assertAlmostEqual(c["contemplation_heartbeat_seconds"], 1 / 60)
        c = self._cfg(contemplation_beats_per_minute="bad", contemplation_beats_per_unit=0)
        self.assertTrue(c["contemplation_via_beat_loop"])
        self.assertEqual((c["contemplation_beats_per_minute"], c["contemplation_beats_per_unit"]), (3600.0, 1))
        c = self._cfg(contemplation_via_beat_loop="yes")
        self.assertFalse(c["contemplation_via_beat_loop"])  # only a real true turns it on

    def test_box_walks_one_unit_per_beat_and_returns_identical_text(self):
        cfg = self._cfg(heartbeat_seconds=1.0)
        b = tb.Box(self.cfgfile)
        self.assertAlmostEqual(b._hb(), 1.0)
        req = cw.request(self.r / "handoff", "cab8967e", self.TEXT)
        n = len(req["units"])
        self.assertTrue(b.contemplation_beat())  # picks up the request and walks unit 1 on this beat
        self.assertAlmostEqual(b._hb(), 1 / 60)  # 60 Hz while walking
        beats = 1
        while b.contemplation_beat():
            beats += 1
        beats += 1
        self.assertEqual(beats, n)
        self.assertAlmostEqual(b._hb(), 1.0)  # back to the configured rate
        res = json.loads((self.r / "handoff" / "contemplation" / f"{req['id']}.result.json").read_text())
        self.assertTrue(res["ok"])
        self.assertEqual(res["text"], self.TEXT)
        self.assertEqual(res["text_sha256"], cw.sha(self.TEXT))
        self.assertEqual((res["units"], res["beats"]), (n, n))
        rows = [json.loads(l) for l in Path(res["trace"]).read_text().splitlines()]
        self.assertEqual(rows[0]["type"], "head")
        self.assertEqual("".join(r["text"] for r in rows[1:]), self.TEXT)
        self.assertIn("mode", rows[1]["perception"])
        self.assertTrue(str(res["trace"]).startswith(str(self.r / "beats")))
        self.assertFalse(list((self.r / "handoff" / "contemplation").glob("*.request.json")))

    def test_beats_per_unit_and_toggle_off(self):
        self._cfg(contemplation_beats_per_unit=3)
        b = tb.Box(self.cfgfile)
        req = cw.request(self.r / "handoff", "c0ffee01", "One. Two. Three.")
        beats = 1
        while b.contemplation_beat():
            beats += 1
        self.assertEqual(beats, 7)  # units on beats 1, 4, 7
        self.write_cfg(enabled=True, contemplation_via_beat_loop=False, contemplation_trace_dir=str(self.r / "beats"))
        b = tb.Box(self.cfgfile)
        cw.request(self.r / "handoff", "c0ffee01", "Ignored while off.")
        self.assertFalse(b.contemplation_beat())
        self.assertTrue(list((self.r / "handoff" / "contemplation").glob("*.request.json")))  # left for later

    def test_bad_request_is_refused(self):
        self._cfg()
        b = tb.Box(self.cfgfile)
        req = cw.request(self.r / "handoff", "c0ffee01", "Real text.")
        f = self.r / "handoff" / "contemplation" / f"{req['id']}.request.json"
        d = json.loads(f.read_text())
        d["units"] = ["Tampered."]
        f.write_text(json.dumps(d))
        self.assertFalse(b.contemplation_beat())
        res = json.loads((self.r / "handoff" / "contemplation" / f"{req['id']}.result.json").read_text())
        self.assertFalse(res["ok"])

    def test_box_ready_reasons(self):
        self._cfg()
        ok, why = cw.box_ready(self.r, self.cfgfile)
        self.assertFalse(ok)
        self.assertIn("restart", why)
        self.write_cfg(enabled=True)
        self.assertIn("toggle", cw.box_ready(self.r, self.cfgfile)[1])

    def test_real_process_walks_at_60_hz(self):
        self._cfg(heartbeat_seconds=1.0)
        env = dict(os.environ, THINKING_BOX_CONFIG=str(self.cfgfile))
        p = subprocess.Popen([sys.executable, "-B", str(MOD / "thinking_box.py"), "run"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        try:
            end = time.time() + 10
            ok, why = False, ""
            while time.time() < end and not ok:
                ok, why = cw.box_ready(self.r, self.cfgfile)
                time.sleep(0.05)
            self.assertTrue(ok, why)
            text = "".join(f"Sentence {i}. " for i in range(30)) + "\nEnd."
            req = cw.request(self.r / "handoff", "cab8967e", text)
            res = cw.wait_result(self.r / "handoff", req["id"], 15)
            self.assertIsNotNone(res)
            self.assertTrue(res["ok"])
            self.assertEqual(res["text"], text)
            self.assertEqual(res["units"], len(req["units"]))
            self.assertGreater(res["achieved_hz"], 5.0)  # the base rate here is 1 Hz; the walk runs at 60 Hz
            self.assertIsNone(p.poll())
        finally:
            p.send_signal(signal.SIGTERM)
            out, err = p.communicate(timeout=10)
        self.assertEqual(p.returncode, 0)
        log = (self.r / "logs" / "thinking_box.log").read_text()
        self.assertIn("contemplation walk START", log)
        self.assertIn("contemplation walk DONE", log)


if __name__ == "__main__":
    unittest.main()
