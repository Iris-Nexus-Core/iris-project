"""Tests for core/closeout.py (close-out driver, E-1) and hot_tables.py overflow find (E-2). 2026-11-24.

Every test builds a small synthetic project tree in a temp folder (code copied from this tree, data invented),
so nothing here reads or writes live memory. Both toggle positions are covered, including that the live event
log starts and stops with the toggle, plus the dependency check, the live-call guard and the epicenter GAP."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "core" / "closeout.py"
CALL = "c0ffee01"
CODE = [("paths.py", None), ("core", "*.py"), ("ai-memory/build_digest.py", None), ("ai-memory/digest_lib", "*.py"),
        ("ai-memory/rolling_layers.py", None),
        ("perception", "*.py"), ("jobs/freshness-gate", "*.py"), ("jobs/freshness-gate/unclosed_calls.json", None),
        ("jobs/continuity", "*.py"), ("config/perception_split.json", None)]


def stamp(t, secs=True):
    return t.strftime("%Y-%m-%d %-I:%M:%S %p MST" if secs else "%Y-%m-%d %-I:%M %p MST")


def build_tree(base: Path, epicenter_call=None):
    tree = base / "tree"
    for rel, pat in CODE:
        s, d = ROOT / rel, tree / rel
        if pat:
            d.mkdir(parents=True, exist_ok=True)
            for f in s.glob(pat):
                shutil.copy2(f, d / f.name)
        else:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
    now = datetime.now().astimezone()
    start, end = now - timedelta(minutes=20), now - timedelta(minutes=10)
    log = f"call-{now:%Y-%m-%d}-99.txt"
    tr = tree / "ai-memory/transcripts"
    lines = [f"# Started {stamp(start)}"] + [f"{stamp(start + timedelta(seconds=30 * i))}  {'You' if i % 2 == 0 else 'Bot'}: line {i} about the garden"
                                            for i in range(10)] + [f"# Ended {stamp(end)}"]
    raw = ("\n".join(lines) + "\n").encode()
    (tr / "raw").mkdir(parents=True)
    (tr / "raw" / log).write_bytes(raw)
    os.chmod(tr / "raw" / log, 0o444)
    import hashlib
    row = {"filename": f"raw/{log}", "name": log, "kind": "final", "source_path": "test", "bytes": len(raw),
           "sha256": hashlib.sha256(raw).hexdigest(), "call_start": stamp(start), "call_end": stamp(start + timedelta(seconds=270)),
           "copied_at": now.isoformat(timespec="seconds")}
    (tr / "MANIFEST.jsonl").write_text(json.dumps(row) + "\n")
    (tr / "summaries").mkdir()
    (tr / "summaries/SUMMARIES.md").write_text("# Summaries (test)\n")
    (tr / "relay").mkdir()
    hot = tree / "ai-memory/hot"
    hot.mkdir(parents=True)
    (hot / "where_we_are.md").write_text("## WHERE WE ARE (old)\n### Open threads\n- old thread\n")
    (hot / "present_shape.md").write_text("# Present shape (old)\n")
    (hot / "HOT_START.txt").write_text("old\n")
    (hot / "HOT_OVERFLOW.md").write_text("# HOT_OVERFLOW test\n\n## 2026-11-18 2:05 PM MST | from: a | sha 111111111111\n```text\napple pie recipe\n```\n\n"
                                         "## 2026-11-18 2:06 PM MST | from: b | sha 222222222222\n```text\nbanana bread\n```\n")
    (hot / "last_call_closed.json").write_text(json.dumps({"call_id": "aaaaaaaa", "log": "call-2026-11-01-01.txt",
                                                           "ended_at": "2026-11-01 1:00:00 PM MST", "note": "old"}) + "\n")
    (tree / "ai-memory/contemplation").mkdir(parents=True)
    (tree / "ai-memory/contemplation/journal.md").write_text("# Journal\n")
    (tree / "ai-memory/closeout-buffer/sealed" / CALL).mkdir(parents=True)
    (tree / "ai-memory/closeout-buffer/sealed" / CALL / "head.json").write_text("{}\n")
    (tree / "research/wins-misses").mkdir(parents=True)
    (tree / "research/wins-misses/Wins_and_Misses_Log.md").write_text("# Wins\n")
    (tree / "experiments/epicenter-snapshot-injection").mkdir(parents=True)
    (tree / "experiments/epicenter-snapshot-injection/observations.md").write_text("# Observations\n")
    (tree / "config/closeout_driver.json").write_text(json.dumps({"closeout_driver": {"enabled": False}}))
    (tree / "config/perception_window.json").write_text(json.dumps({"digest_mode": "near_field"}))
    vc = base / "voice-calls"
    vc.mkdir()
    ms = lambda t: int(t.timestamp() * 1000)
    turns = [{"speaker": "user" if i % 2 == 0 else "assistant", "text": f"turn {i} about the garden", "atMs": ms(start) + i * 20000} for i in range(12)]
    (vc / f"call-{CALL}-0000-0000-0000-000000000000.json").write_text(json.dumps(
        {"startedAtMs": ms(start), "endedAtMs": ms(end), "durationMs": ms(end) - ms(start), "ending": "hung-up", "turns": turns, "toolCalls": []}))
    (base / "watch-run").mkdir()
    (base / "gate").mkdir()
    (base / "gate/manifest.json").write_text(json.dumps({"generated_at": "test", "files": []}))
    if epicenter_call:
        r = subprocess.run([sys.executable, str(tree / "core/epicenter.py"), "open", "--call", epicenter_call, "--quiet"],
                           env=dict(os.environ, IRIS_PROJECT_ROOT=str(tree)), capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    notes = base / "notes.md"
    notes.write_text(f"""call: {CALL}
log: auto
ended: auto
=== SUMMARY ===
# This block is call {{CALL8}}.
### Intent
- Test call {CALL} about the garden.
### Decisions
- none
### Open threads
- none
### Feel of the call
- calm
### Side conversations
- none
### Personal/contentious
- none
=== WINS ===
## {{STAMP}} — Close-out, call {{CALL8}} / official {{LOG}}
- win: test
=== WHERE_WE_ARE ===
## WHERE WE ARE (test, close-out of {{CALL8}})
### Open threads
- new thread
=== PRESENT_SHAPE ===
# Present shape (close-out of {{CALL8}}, {{STAMP}})
Garden talk.
=== LAST_CALL_RECAP ===
call {{CALL8}} / official {{LOG}}: garden talk.
=== JOURNAL ===
## after call {{CALL8}}
Quiet call.
Open question: does a quiet call still leave something to sit with?
=== OVERFLOW: where_we_are.md > Open threads | replaced at close-out of {{CALL8}} ===
- old thread
""")
    return tree, log, notes


class DriverTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="closeout-test-"))
        self.tree, self.log, self.notes = build_tree(self.base, getattr(self, "epicenter_call", None))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("CLOSEOUT_", "IRIS_PROJECT_ROOT"))}
        self.env.update(CLOSEOUT_DRIVER_CONFIG=str(self.tree / "config/closeout_driver.json"),
                        CLOSEOUT_VOICE_CALLS=str(self.base / "voice-calls"), RELAY_CLOSEOUT_RELAY_DIR=str(self.base / "voice-calls"),
                        BUILD_DIGEST_VOICE_CALLS=str(self.base / "voice-calls"), UNCLOSED_CALLS_RELAY_DIR=str(self.base / "voice-calls"),
                        CLOSEOUT_WATCH_RUN_DIR=str(self.base / "watch-run"), CLOSEOUT_SCRATCH_PARENT=str(self.base / "scratch"),
                        CORE_GATE_MANIFEST=str(self.base / "gate/manifest.json"), CORE_GATE_QUEUE_MD=str(self.base / "gate/q.md"),
                        CORE_GATE_QUEUE_JSONL=str(self.base / "gate/q.jsonl"), CORE_GATE_LOG=str(self.base / "gate/log.md"),
                        PYTHONDONTWRITEBYTECODE="1",
                        CLOSEOUT_DRAIN="inline")  # two-stage close-out: drain in-process so the tests see stage 2 too

    def tearDown(self):
        for f in self.base.rglob("*"):
            if f.is_file() and not f.is_symlink():
                os.chmod(f, 0o644)
        shutil.rmtree(self.base, ignore_errors=True)

    def toggle(self, on: bool):
        (self.tree / "config/closeout_driver.json").write_text(json.dumps({"closeout_driver": {"enabled": on}}))

    def run_driver(self, *extra, env=None):
        return subprocess.run([sys.executable, str(DRIVER), *extra], env=env or self.env, capture_output=True, text=True, timeout=300)

    def live(self):
        return self.run_driver("run", CALL, "--notes", str(self.notes), "--root", str(self.tree))

    def events(self):
        p = self.tree / "jobs/closeout-driver/logs/events.jsonl"
        return p.read_text().splitlines() if p.exists() else []

    def summaries(self):
        return (self.tree / "ai-memory/transcripts/summaries/SUMMARIES.md").read_text()

    # ---- toggle OFF
    def test_toggle_off_live_refused_and_nothing_written(self):
        before = self.summaries()
        r = self.live()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("driver is OFF", r.stderr)
        self.assertEqual(self.summaries(), before)
        self.assertEqual(self.events(), [])
        self.assertFalse((self.tree / "reviews").exists())

    def test_env_override_beats_config(self):
        self.toggle(True)
        env = dict(self.env, CLOSEOUT_DRIVER_ENABLED="0")
        r = self.run_driver("run", CALL, "--notes", str(self.notes), "--root", str(self.tree), env=env)
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.events(), [])

    def test_shadow_runs_with_toggle_off_and_keeps_live_log_empty(self):
        copy = self.base / "copy"
        shutil.copytree(self.tree, copy, symlinks=True)
        r = self.run_driver("run", CALL, "--notes", str(self.notes), "--root", str(copy), "--shadow", "--run-dir", str(self.base / "run"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(st["status"].startswith("OK"), st)
        self.assertTrue((self.base / "run/events.jsonl").read_text().strip())
        self.assertFalse((copy / "jobs/closeout-driver/logs/events.jsonl").exists())
        self.assertNotIn(CALL, self.summaries())  # the source tree is untouched

    def test_shadow_may_not_target_live_root(self):
        r = self.run_driver("run", CALL, "--notes", str(self.notes), "--root", str(ROOT), "--shadow")
        self.assertEqual(r.returncode, 3)
        self.assertIn("may not point at the live project root", r.stderr)

    # ---- toggle ON
    def test_toggle_on_full_run(self):
        self.toggle(True)
        raw = (self.tree / "ai-memory/transcripts/raw" / self.log).read_bytes()
        pre = self.summaries()
        r = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(st["steps_done"], 14, st)  # 2026-11-28 two-stage close-out: 14 critical steps (WARM retired earlier)
        self.assertTrue(all(st["verify"].values()), st)
        s = self.summaries()
        self.assertTrue(s.startswith(pre))
        self.assertIn(f"## {self.log} |", s)
        self.assertIn(f"## relay-{CALL} |", s)
        self.assertLess(s.index(f"## {self.log} |"), s.index(f"## relay-{CALL} |"))
        flag = json.loads((self.tree / "ai-memory/hot/last_call_closed.json").read_text())
        self.assertEqual(flag["call_id"], CALL)
        self.assertEqual((self.tree / "ai-memory/transcripts/raw" / self.log).read_bytes(), raw)
        wwa = (self.tree / "ai-memory/hot/where_we_are.md").read_text()
        self.assertIn("- new thread", wwa)
        self.assertNotIn("### Design decisions", wwa)
        self.assertNotIn("### Philosophical threads", wwa)
        self.assertNotIn("- old thread", wwa)
        self.assertEqual(wwa.count("Guardrails and Guest's consent: ai-memory/GUARDRAILS.md (locked, load-time)."), 1)
        self.assertEqual(wwa.count("Standing talk preferences and philosophical threads: IDENTITY_CORE.md Layer 2 / Layer 3 (load-time)."), 1)
        self.assertIn("- old thread", (self.tree / "ai-memory/hot/HOT_OVERFLOW.md").read_text())
        hs = (self.tree / "ai-memory/hot/HOT_START.txt").read_bytes()
        self.assertLessEqual(len(hs), 13000)
        self.assertIn(CALL.encode(), hs)
        self.assertIn(f"relay-{CALL}", (self.tree / "ai-memory/hot/near_field_digest.txt").read_text())
        self.assertNotIn("{STAMP}", (self.tree / "research/wins-misses/Wins_and_Misses_Log.md").read_text())
        run = Path(st["run_dir"])
        self.assertTrue((run / "pre-edit-copies/ai-memory/transcripts/summaries/SUMMARIES.md").is_file())
        ev = [json.loads(l)["event"] for l in self.events()]
        self.assertEqual(ev[0], "start"); self.assertEqual(ev[-1], "end")
        self.assertIn("step", ev)
        # Two-stage close-out (2026-11-28): the epicenter check is deferred, so a missing epicenter.md is no longer a
        # stage-1 gap; the drain records it instead.
        self.assertEqual(st["status"], "OK", st)
        items = {i["step"]: i for i in st["deferred"]["drain"]["items"]}
        self.assertEqual(set(items), {"wins", "journal", "epicenter"})
        self.assertIn("no hot/epicenter.md", items["epicenter"]["result"])

    def test_events_start_and_stop_with_toggle(self):
        self.toggle(True)
        self.assertEqual(self.live().returncode, 0)
        n_on = len(self.events())
        self.assertGreater(n_on, 0)
        self.toggle(False)
        self.assertEqual(self.live().returncode, 3)
        self.assertEqual(len(self.events()), n_on)          # stopped with the toggle
        self.toggle(True)
        r = self.live()                                      # same call again: refused at preflight (already closed)
        self.assertEqual(r.returncode, 1)
        self.assertIn("already has", r.stdout)
        self.assertGreater(len(self.events()), n_on)         # logging resumed with the toggle

    def test_live_call_guard_refuses_other_call(self):
        self.toggle(True)
        (self.base / "watch-run/deadbeef.pid").write_text(str(os.getpid()))
        pre = self.summaries()
        r = self.live()
        self.assertEqual(r.returncode, 1)
        self.assertIn("live call for a different call", r.stdout)
        self.assertEqual(self.summaries(), pre)
        copy = self.base / "copy"
        shutil.copytree(self.tree, copy, symlinks=True)
        r = self.run_driver("run", CALL, "--notes", str(self.notes), "--root", str(copy), "--shadow", "--run-dir", str(self.base / "run"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("shadow run during live call", r.stdout)

    def test_epicenter_mismatch_is_gap_not_failure(self):
        subprocess.run([sys.executable, str(self.tree / "core/epicenter.py"), "open", "--call", "11111111", "--quiet"],
                       env=dict(self.env, IRIS_PROJECT_ROOT=str(self.tree)), check=True)
        before = (self.tree / "ai-memory/hot/epicenter.md").read_bytes()
        self.toggle(True)
        r = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(st["status"], "OK")  # deferred check: recorded on the queue, not a stage-1 gap
        epi = [i for i in st["deferred"]["drain"]["items"] if i["step"] == "epicenter"][0]
        self.assertTrue(epi["ok"], epi)
        self.assertIn("holds call 11111111", epi["result"])
        self.assertEqual((self.tree / "ai-memory/hot/epicenter.md").read_bytes(), before)

    def test_epicenter_same_call_is_closed(self):
        subprocess.run([sys.executable, str(self.tree / "core/epicenter.py"), "open", "--call", CALL, "--quiet"],
                       env=dict(self.env, IRIS_PROJECT_ROOT=str(self.tree)), check=True)
        self.toggle(True)
        r = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("state closed", (self.tree / "ai-memory/hot/epicenter.md").read_text())
        st = json.loads(r.stdout.strip().splitlines()[-1])
        epi = [i for i in st["deferred"]["drain"]["items"] if i["step"] == "epicenter"][0]
        self.assertIn("closed by the deferred check", epi["result"])

    def test_epicenter_already_closed_is_not_restamped(self):
        env = dict(self.env, IRIS_PROJECT_ROOT=str(self.tree))
        for cmd in (["open", "--call", CALL, "--quiet"], ["close", "--call", CALL, "--quiet"]):
            subprocess.run([sys.executable, str(self.tree / "core/epicenter.py"), *cmd], env=env, check=True)
        before = (self.tree / "ai-memory/hot/epicenter.md").read_bytes()
        self.toggle(True)
        r = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout.strip().splitlines()[-1])
        epi = [i for i in st["deferred"]["drain"]["items"] if i["step"] == "epicenter"][0]
        self.assertIn("already closed", epi["result"])
        self.assertEqual((self.tree / "ai-memory/hot/epicenter.md").read_bytes(), before)

    # ---- dependency checks
    def test_deps_ok_then_missing_script_refuses(self):
        r = self.run_driver("deps", "--root", str(self.tree))
        self.assertEqual(r.returncode, 0, r.stdout)
        (self.tree / "jobs/freshness-gate/relay_closeout.py").unlink()
        r = self.run_driver("deps", "--root", str(self.tree))
        self.assertEqual(r.returncode, 1)
        self.assertIn("relay_closeout.py", r.stdout)
        self.toggle(True)
        r = self.live()
        self.assertEqual(r.returncode, 1)
        self.assertIn("dependency check failed", r.stdout)
        self.assertNotIn(CALL, self.summaries())

    def test_deps_recap_marker_and_missing_wwa(self):
        ht = self.tree / "core/hot_tables.py"
        ht.write_text(ht.read_text().replace("LAST_CALL_RECAP = ", "RECAP_GONE = "))
        wwa = self.tree / "ai-memory/hot/where_we_are.md"
        wwa.unlink()
        r = self.run_driver("deps", "--root", str(self.tree))
        self.assertEqual(r.returncode, 1)
        self.assertIn("LAST_CALL_RECAP", r.stdout)
        self.assertIn("where_we_are.md", r.stdout)
        self.assertNotIn("Design decisions", r.stdout)

    def test_live_deps_ok(self):
        r = self.run_driver("deps")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('"toggle_enabled"', r.stdout)

    # ---- notes validation
    def test_notes_missing_section_refused_before_writes(self):
        self.toggle(True)
        self.notes.write_text(self.notes.read_text().replace("=== JOURNAL ===\n## after call {CALL8}\nQuiet call.\nOpen question: does a quiet call still leave something to sit with?\n", ""))
        pre = self.summaries()
        r = self.live()
        self.assertEqual(r.returncode, 1)
        self.assertIn("JOURNAL", r.stdout)
        self.assertEqual(self.summaries(), pre)

    def test_present_shape_cap_refused_before_writes(self):
        self.toggle(True)
        self.notes.write_text(self.notes.read_text().replace("Garden talk.", "x" * 2100))
        pre = self.summaries()
        r = self.live()
        self.assertEqual(r.returncode, 1)
        self.assertIn("PRESENT_SHAPE", r.stdout)
        self.assertEqual(self.summaries(), pre)

    # ---- compare
    def test_compare_two_identical_shadows_match(self):
        a, b = self.base / "a", self.base / "b"
        shutil.copytree(self.tree, a, symlinks=True); shutil.copytree(self.tree, b, symlinks=True)
        for t, rd in ((a, "run-a"), (b, "run-b")):
            r = self.run_driver("run", CALL, "--notes", str(self.notes), "--root", str(t), "--shadow", "--run-dir", str(self.base / rd))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_driver("compare", "--driver", str(self.base / "run-a"), "--manual", str(self.base / "run-b"), "--manual-root", str(b))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["overall"], "MATCH")
        # a manual close-out that wrote something else is reported
        j = b / "ai-memory/contemplation/journal.md"
        os.chmod(j, 0o644); j.write_text(j.read_text() + "extra line\n")
        r = self.run_driver("compare", "--driver", str(self.base / "run-a"), "--manual", str(self.base / "run-b"), "--manual-root", str(b))
        self.assertNotEqual(json.loads(r.stdout)["artifacts"]["journal"], "MATCH")

    def test_template_prints_sections(self):
        r = self.run_driver("template", CALL)
        for s in ("=== SUMMARY ===", "=== WINS ===", "=== WHERE_WE_ARE ===", "=== PRESENT_SHAPE ===", "=== LAST_CALL_RECAP ===", "=== JOURNAL ==="):
            self.assertIn(s, r.stdout)
        self.assertIn("end this entry with its own open question", r.stdout)
        self.assertIn("Open question:", r.stdout)

    def test_journal_missing_open_question_refused_before_writes(self):
        self.toggle(True)
        self.notes.write_text(self.notes.read_text().replace(
            "Open question: does a quiet call still leave something to sit with?\n", ""))
        pre = self.summaries()
        r = self.live()
        self.assertEqual(r.returncode, 1)
        self.assertIn("open question", r.stdout.lower())
        self.assertEqual(self.summaries(), pre)


class OverflowFindTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="overflow-find-"))
        self.tree, _, _ = build_tree(self.base)

    def tearDown(self):
        for f in self.base.rglob("*"):
            if f.is_file() and not f.is_symlink():
                os.chmod(f, 0o644)
        shutil.rmtree(self.base, ignore_errors=True)

    def find(self, *words):
        return subprocess.run([sys.executable, str(self.tree / "core/hot_tables.py"), "overflow", "find", *words],
                              env=dict(os.environ, IRIS_PROJECT_ROOT=str(self.tree)), capture_output=True, text=True)

    def test_only_matching_blocks_printed(self):
        before = (self.tree / "ai-memory/hot/HOT_OVERFLOW.md").read_bytes()
        r = self.find("APPLE")
        self.assertEqual(r.returncode, 0)
        self.assertIn("1 of 2 blocks match", r.stdout)
        self.assertIn("apple pie", r.stdout)
        self.assertNotIn("banana", r.stdout)
        self.assertNotIn("# HOT_OVERFLOW test", r.stdout)
        self.assertEqual((self.tree / "ai-memory/hot/HOT_OVERFLOW.md").read_bytes(), before)  # read-only

    def test_all_words_vs_any(self):
        self.assertEqual(self.find("apple", "banana").returncode, 1)
        r = self.find("apple", "banana", "--any")
        self.assertEqual(r.returncode, 0)
        self.assertIn("2 of 2 blocks match", r.stdout)

    def test_no_words_is_usage_error(self):
        self.assertNotEqual(self.find().returncode, 0)


class ContemplationBeatLoopTests(unittest.TestCase):
    """Step 12 through the thinking box's beat loop (Drayden, call cab8967e, 2026-11-25 1:22 AM MST): the journal
    gets exactly the same text whether the box walks it or not; any problem falls back to the direct write."""
    setUp, tearDown, toggle = DriverTests.setUp, DriverTests.tearDown, DriverTests.toggle
    run_driver, live = DriverTests.run_driver, DriverTests.live
    JOURNAL = "## after call {CALL8}\nQuiet call.\nOpen question: does a quiet call still leave something to sit with?"

    def _expected_journal(self):
        return "# Journal\n\n" + self.JOURNAL.replace("{CALL8}", CALL) + "\n"

    def setup_box(self, toggle=True, capable=True):
        job = self.tree / "jobs/thinking-box"
        job.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "jobs/thinking-box/contemplation_walk.py", job / "contemplation_walk.py")
        (self.tree / "config/thinking_box.json").write_text(json.dumps({"thinking_box": {
            "enabled": True, "contemplation_via_beat_loop": toggle, "contemplation_beats_per_minute": 3600,
            "contemplation_walk_timeout_seconds": 3}}))
        if capable:
            (job / "run").mkdir(exist_ok=True)
            (job / "run/thinking_box.pid").write_text(f"{os.getpid()}\n")
            (job / "run/capabilities.json").write_text(json.dumps({"pid": os.getpid(), "features": ["contemplation_walk"]}))
        return job

    def fake_box(self, job):
        """A stand-in box loop in this process: the real Walker, stepped at about 60 Hz."""
        import threading, time, importlib.util as u
        spec = u.spec_from_file_location("cw_test", job / "contemplation_walk.py")
        cw = u.module_from_spec(spec); spec.loader.exec_module(cw)
        w = cw.Walker(job / "handoff", self.base / "beats")
        stop = threading.Event()

        def loop():
            while not stop.is_set():
                if w.active or w.poll():
                    w.step({"mode": "full"})
                time.sleep(1 / 60)
        t = threading.Thread(target=loop, daemon=True); t.start()
        return stop

    def state(self, r):
        st = json.loads(r.stdout.strip().splitlines()[-1])
        return json.loads((Path(st["run_dir"]) / "state.json").read_text())

    def journal_item(self, r):
        """The journal step now runs in stage 2 (inline drain in these tests): its result, warnings and walk."""
        items = self.state(r)["deferred"]["drain"]["items"]
        return [i for i in items if i["step"] == "journal"][0]

    def test_journal_walked_through_beat_loop_is_identical(self):
        self.toggle(True)
        stop = self.fake_box(self.setup_box())
        try:
            r = self.live()
        finally:
            stop.set()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.tree / "ai-memory/contemplation/journal.md").read_text(), self._expected_journal())
        item = self.journal_item(r)
        self.assertIn("through the beat loop", item["result"])
        self.assertTrue(item["contemplation_walk"]["ok"])
        self.assertEqual(item["contemplation_walk"]["units"], 3)
        traces = list((self.base / "beats").glob(f"{CALL}-*.beats.jsonl"))
        self.assertEqual(len(traces), 1)

    def test_no_capability_falls_back_with_warning(self):
        self.toggle(True)
        self.setup_box(capable=False)
        r = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.tree / "ai-memory/contemplation/journal.md").read_text(), self._expected_journal())
        item = self.journal_item(r)
        self.assertIn("restart", item["result"])
        self.assertTrue(any("beat loop not used" in w for w in item["warnings"]), item["warnings"])

    def test_toggle_off_is_the_old_direct_write(self):
        self.toggle(True)
        self.setup_box(toggle=False)
        r = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.tree / "ai-memory/contemplation/journal.md").read_text(), self._expected_journal())
        item = self.journal_item(r)
        self.assertIn("toggle", item["result"])
        self.assertFalse(any("beat loop" in w for w in item["warnings"] + self.state(r)["warnings"]))
        self.assertFalse((self.tree / "jobs/thinking-box/handoff").exists())

    def test_box_that_never_answers_times_out_to_direct_write(self):
        self.toggle(True)
        self.setup_box()  # capability announced, but no loop is running
        r = self.live()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.tree / "ai-memory/contemplation/journal.md").read_text(), self._expected_journal())
        self.assertTrue(any("timed out" in w for w in self.journal_item(r)["warnings"]))


class TwoStageTests(unittest.TestCase):
    """Two-stage close-out (Drayden, live call 77659293, 2026-11-28 9:11 PM MST, t3153u): stage 1 is the critical path
    only; the habit-only steps go to an on-disk queue that drains later, oldest first, idempotent, failures kept."""
    setUp, tearDown, toggle = DriverTests.setUp, DriverTests.tearDown, DriverTests.toggle
    run_driver, summaries = DriverTests.run_driver, DriverTests.summaries

    def run_off(self, *extra):
        r = self.run_driver("run", CALL, "--notes", str(self.notes), "--root", str(self.tree), "--drain", "off", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def queue_rows(self):
        p = self.tree / "jobs/closeout-driver/queue/deferred.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []

    def drain(self, *extra):
        r = self.run_driver("drain", "--root", str(self.tree), *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def files(self):
        return {k: (self.tree / v).read_text() for k, v in (("wins", "research/wins-misses/Wins_and_Misses_Log.md"),
                                                              ("journal", "ai-memory/contemplation/journal.md"),
                                                              ("obs", "experiments/epicenter-snapshot-injection/observations.md"))}

    def test_critical_path_only_and_verify_passes_with_items_pending(self):
        sys.path.insert(0, str(ROOT / "core"))
        import closeout as C
        self.assertEqual(C.STEPS, ["preflight", "backups", "relay_dump", "summary", "pointer", "close_flag", "overflow",
                                   "where_we_are", "present_shape", "recap", "hot_start", "digest", "defer", "verify"])
        self.assertFalse(set(C.STEPS) & {"addenda", "wins", "journal", "observations", "epicenter"})
        self.toggle(True)
        before = self.files()
        st = self.run_off()
        self.assertEqual(st["status"], "OK", st)
        self.assertTrue(all(st["verify"].values()), st)           # verify passes with every deferred item still pending
        self.assertEqual(self.files(), before)                     # no habit-only write in stage 1
        self.assertIn(f"## {self.log} |", self.summaries())        # the critical writes are there
        q = self.queue_rows()
        self.assertEqual([r["step"] for r in q], ["wins", "journal", "epicenter"])
        self.assertTrue(all(r["op"] == "enqueue" for r in q))
        self.assertEqual(st["deferred"]["queue"]["pending"], 3)
        self.assertLess(st["critical_path_s"], 30)

    def test_enqueue_is_idempotent(self):
        sys.path.insert(0, str(ROOT / "core"))
        import closeout_queue as Q
        item = {"id": "aaaaaaaa:wins:x", "call8": "aaaaaaaa", "step": "wins", "section_text": "w"}
        self.assertTrue(Q.enqueue(self.tree, item))
        self.assertFalse(Q.enqueue(self.tree, item))
        self.assertEqual(len(self.queue_rows()), 1)
        self.assertEqual(len(Q.pending(self.tree)), 1)

    def test_drain_applies_oldest_first_and_respects_max(self):
        self.toggle(True)
        self.run_off()
        out = self.drain("--max", "1")
        self.assertEqual([i["step"] for i in out["items"]], ["wins"])   # oldest first
        self.assertEqual(out["pending_after"], 2)
        self.assertIn(f"Close-out, call {CALL}", self.files()["wins"])
        self.assertNotIn("Quiet call.", self.files()["journal"])
        out = self.drain()
        self.assertEqual([i["step"] for i in out["items"]], ["journal", "epicenter"])
        self.assertEqual(out["pending_after"], 0)
        self.assertEqual(self.drain()["items"], [])                     # nothing left: a further drain is a no-op
        self.assertEqual(self.files()["wins"].count(f"Close-out, call {CALL}"), 1)
        self.assertEqual(self.files()["journal"].count("Quiet call."), 1)

    def test_failed_item_stays_queued_and_retries(self):
        self.toggle(True)
        st = self.run_off()
        self.assertEqual(st["status"], "OK")
        j = self.tree / "ai-memory/contemplation/journal.md"
        j.rename(j.with_name("journal.md.away"))
        out = self.drain()
        res = {i["step"]: i for i in out["items"]}
        self.assertFalse(res["journal"]["ok"])
        self.assertIn("missing", res["journal"]["error"])
        self.assertTrue(res["wins"]["ok"] and res["epicenter"]["ok"])
        self.assertEqual(out["pending_after"], 1)                       # the failure stays queued
        self.assertTrue(any(r["op"] == "fail" for r in self.queue_rows()))
        j.with_name("journal.md.away").rename(j)
        out = self.drain()
        self.assertEqual([(i["step"], i["ok"]) for i in out["items"]], [("journal", True)])
        self.assertEqual(out["pending_after"], 0)
        self.assertEqual(self.files()["journal"].count("Quiet call."), 1)

    def test_interrupted_attempt_is_not_written_twice(self):
        self.toggle(True)
        self.run_off()
        sys.path.insert(0, str(ROOT / "core"))
        import closeout_queue as Q
        wins = [it for it in Q.pending(self.tree) if it["step"] == "wins"][0]
        block = "## 2026-11-28 9:30 PM MST — Close-out, call c0ffee01 / official x\n- win: test"
        Q.mark(self.tree, wins["id"], "attempt", target="wins", block=block)   # a drain that died after writing ...
        w = self.tree / "research/wins-misses/Wins_and_Misses_Log.md"
        w.write_text(w.read_text() + "\n" + block + "\n")                         # ... but before its 'done' row
        out = self.drain()
        res = {i["step"]: i for i in out["items"]}
        self.assertIn("already applied", res["wins"]["result"])
        self.assertEqual(w.read_text().count("- win: test"), 1)

    def test_addenda_deferred_as_own_dated_block(self):
        self.toggle(True)
        self.notes.write_text(self.notes.read_text().replace(
            "=== WINS ===", "=== SUMMARIES_ADDENDA ===\nNOTE: late fact for {CALL8}.\n---\n=== WINS ==="))
        pre = self.summaries()
        st = self.run_off()
        mid = self.summaries()
        self.assertNotIn("late fact", mid)                               # not in stage 1
        self.drain()
        s = self.summaries()
        self.assertTrue(s.startswith(mid) and mid.startswith(pre))      # append-only
        tail = s[len(mid):]
        self.assertIn(f"## addendum-{CALL} | ", tail)
        self.assertIn("### Addendum (call c0ffee01", tail)
        self.assertIn(f"NOTE: late fact for {CALL}.", tail)
        self.assertLess(s.index(f"## {self.log} |"), s.index(f"## addendum-{CALL} |"))

    def test_detached_drain_runs_after_stage_one(self):
        import time
        self.toggle(True)
        r = self.run_driver("run", CALL, "--notes", str(self.notes), "--root", str(self.tree), "--drain", "detached")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(st["deferred"]["drain"]["mode"], "detached")
        deadline = time.time() + 30
        while time.time() < deadline and "Quiet call." not in self.files()["journal"]:
            time.sleep(0.1)
        while time.time() < deadline and sum(1 for x in self.queue_rows() if x["op"] == "done") < 3:
            time.sleep(0.1)
        self.assertIn("Quiet call.", self.files()["journal"])
        self.assertEqual(sum(1 for x in self.queue_rows() if x["op"] == "done"), 3)
        time.sleep(0.3)  # let the drain process exit before tearDown removes its tree

    def test_only_one_drain_at_a_time(self):
        self.toggle(True)
        self.run_off()
        sys.path.insert(0, str(ROOT / "core"))
        import closeout_queue as Q
        with Q.lock(self.tree, "drain", blocking=False) as got:
            self.assertTrue(got)
            out = self.drain()
        self.assertEqual(out["note"], "another drain is running")
        self.assertEqual(self.drain()["pending_after"], 0)


if __name__ == "__main__":
    unittest.main()
