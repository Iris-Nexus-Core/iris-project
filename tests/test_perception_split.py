"""Perception split (Drayden, voice call 2de6b802, 2026-11-18 9:30 AM MST).

Shows: the context path (warm last_turns, the staged near-field digest, the HOT_START builders) no
longer takes in perception data while perception_split.enabled is true; the old path still works
when it is false; the perception store indexes capture artifacts read-only; and the pull tool,
prefs and audit behave as documented. Hermetic: everything runs in temp folders."""
import hashlib, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

import importlib.util as _ilu  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
OT = PROJECT_ROOT
PERC = OT / "perception"
sys.path.insert(0, str(OT)); sys.path.insert(0, str(OT / "core")); sys.path.insert(0, str(PERC))
import perception_flag as pf  # noqa: E402
import post_interaction_capture as pic  # noqa: E402

LOG = """# Call capture log (Grok Bot)
# Started 2026-11-18 9:00:00 AM MST
# You: Microphone (Headset) (Windows default)
# Them: Windows per-app capture, Grok Bot main process 1, including its process tree
# Raw audio kept (48 kbps mono Opus): audio\\call-2026-11-18-01-you.opus, audio\\call-2026-11-18-01-bot.opus
2026-11-18 9:00:01 AM MST  You: Can you check the build status for me please?
2026-11-18 9:00:05 AM MST  Bot: The build finished and all forty tests passed this morning.
2026-11-18 9:00:07 AM MST  You: Great, then let's move on to the next item.
2026-11-18 9:00:09 AM MST  You: The build finished and all forty tests passed this morning.
2026-11-18 9:00:15 AM MST  Bot: Next is the quote PDF.
# Ended 2026-11-18 9:00:20 AM MST
"""
ECHO = "The build finished and all forty tests passed this morning."


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class Env:
    def __init__(self, **kv):
        self.kv, self.old = kv, {}

    def __enter__(self):
        for k, v in self.kv.items():
            self.old[k] = os.environ.get(k); os.environ[k] = v

    def __exit__(self, *a):
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


class FlagTests(unittest.TestCase):
    def test_default_on_and_env_override(self):
        with tempfile.TemporaryDirectory() as d:
            with Env(PERCEPTION_SPLIT_CONFIG=str(Path(d) / "missing.json")):
                os.environ.pop("PERCEPTION_SPLIT_ENABLED", None)
                self.assertTrue(pf.enabled())
            cfg = Path(d) / "c.json"; cfg.write_text(json.dumps({"perception_split": {"enabled": False}}))
            with Env(PERCEPTION_SPLIT_CONFIG=str(cfg)):
                os.environ.pop("PERCEPTION_SPLIT_ENABLED", None)
                self.assertFalse(pf.enabled())
                with Env(PERCEPTION_SPLIT_ENABLED="1"):
                    self.assertTrue(pf.enabled())

    def test_master_file_defaults_to_split(self):
        data = json.loads((OT / "config/perception_split.json").read_text())
        self.assertTrue(data["perception_split"]["enabled"])

    def test_echo_lines_found(self):
        found = pf.echo_lines(LOG)
        lines = LOG.splitlines()
        self.assertEqual([lines[i - 1].split("You: ")[1] for i in found], [ECHO])


class WarmContextPath(unittest.TestCase):
    def test_last_turns_split_on_drops_echo(self):
        with Env(PERCEPTION_SPLIT_ENABLED="1"):
            body = "\n".join(t["text"] for t in pic.last_turns(LOG, 12))
        self.assertNotIn("You: " + ECHO, body)
        self.assertIn("Bot: " + ECHO, body)
        self.assertIn("let's move on", body)

    def test_last_turns_old_path_keeps_echo(self):
        with Env(PERCEPTION_SPLIT_ENABLED="0"):
            body = "\n".join(t["text"] for t in pic.last_turns(LOG, 12))
        self.assertIn("You: " + ECHO, body)

    def test_capture_writes_clean_last_turns_and_leaves_raw_untouched(self):
        with tempfile.TemporaryDirectory() as d, Env(PERCEPTION_SPLIT_ENABLED="1"):
            src = Path(d) / "call-2026-11-18-01.txt"; src.write_text(LOG)
            before = sha(src)
            pic.capture(Path(d) / "warm", src, "call-2026-11-18-01.txt", "voice-pc", "Test note.")
            lt = (Path(d) / "warm/last_turns.md").read_text()
            self.assertNotIn("You: " + ECHO, lt)
            for frag in ('"duration_s"', "hold_start", ".opus"):
                self.assertNotIn(frag, lt)
            self.assertEqual(sha(src), before)


class StagedDigest(unittest.TestCase):
    """The PC near-field digest copy staged in tools/pc-staging/pending-pc/perception-split (not deployed)."""

    def build(self, split):
        code = f"""
import os, sys
from pathlib import Path
sys.path.insert(0, {str(OT / 'ai-memory' / 'digest_lib')!r})
import call_context as cc
cc.LOG_DIR = Path({str(self.logs)!r})
sys.path.insert(0, {str(OT / 'tools' / 'pc-staging' / 'pending-pc' / 'perception-split')!r})
import near_field_digest as nf
nf.PERCEPTION_OUT = Path({str(self.perc)!r})
sys.stdout.write(nf.build())
"""
        env = dict(os.environ, PERCEPTION_SPLIT_ENABLED="1" if split else "0")
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True).stdout

    def test_digest_split_on_and_off(self):
        with tempfile.TemporaryDirectory() as d:
            self.logs, self.perc = Path(d) / "logs", Path(d) / "perception"
            self.logs.mkdir(); (self.logs / "call-2026-11-18-01.txt").write_text(LOG)
            on, off = self.build(True), self.build(False)
            self.assertIn("Perception split ON: 1 mic line", on)
            self.assertNotIn("Drayden: " + ECHO, on)
            self.assertIn("Drayden: " + ECHO, off)
            self.assertTrue((self.perc / "call-2026-11-18-01.echo.jsonl").exists())
            self.assertIn("Perception split OFF", off)


class ContextBuildersStatic(unittest.TestCase):
    def test_hot_start_builders_do_not_read_perception(self):
        for rel in ("core/hot_tables.py", "core/context_map.py", "jobs/continuity/hot_section.py",
                    "jobs/freshness-gate/freshness_gate.py"):
            p = OT / rel
            if not p.exists():
                continue
            s = p.read_text()
            for frag in ("perception/", "perception_flag", ".holds.jsonl", ".turns.jsonl", ".opus", "derived/echo"):
                self.assertNotIn(frag, s, f"{rel} references {frag}")


class StoreAndPull(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); d = Path(self.tmp.name)
        self.root, self.home = d / "ot", d / "store"
        raw = self.root / "ai-memory/transcripts/raw"; raw.mkdir(parents=True)
        self.raw = raw / "call-2026-11-18-01.txt"; self.raw.write_text(LOG)
        side = self.root / "ai-memory/transcripts/incoming/sidecars"; side.mkdir(parents=True)
        (side / "call-2026-11-18-01.holds.jsonl").write_text(
            json.dumps({"event": "hold_end", "held_s": 12.5}) + "\n" +
            json.dumps({"event": "mutual_silence_end", "held_s": 11.0}) + "\n")
        (side / "call-2026-11-18-01.turns.jsonl").write_text(json.dumps({"index": 1, "duration_s": 1.0}) + "\n")
        self.env = Env(PERCEPTION_HOME=str(self.home), PERCEPTION_OPENTRAIN_ROOT=str(self.root))
        self.env.__enter__()
        import importlib, perception
        self.P = importlib.reload(perception)

    def tearDown(self):
        self.env.__exit__(); self.tmp.cleanup()

    def test_index_is_read_only_and_keeps_audio_on_pc(self):
        before = sha(self.raw)
        rows, man = self.P.build_index()
        self.assertEqual(sha(self.raw), before)
        kinds = {r["kind"] for r in rows}
        self.assertTrue({"capture_meta", "echo_flags", "audio_pointer", "holds_sidecar", "turns_sidecar"} <= kinds)
        for r in rows:
            if r["kind"] == "audio_pointer":
                self.assertEqual(r["location"], "pc"); self.assertFalse(r["copied"])
        self.assertEqual(list(self.home.rglob("*.opus")), [])
        echo = [r for r in rows if r["kind"] == "echo_flags"][0]
        self.assertEqual(echo["echo_lines"], 1)
        self.assertTrue((self.home / "MANIFEST.json").exists())

    def test_pull_quality_filters_and_log(self):
        self.P.build_index()
        low, rec = self.P.pull(quality="low")
        self.assertIn("call-2026-11-18-01", low); self.assertIn("echo 1", low); self.assertNotIn(ECHO, low)
        std, _ = self.P.pull(quality="standard", call="2026-11-18-01")
        self.assertIn(ECHO[:40], std)
        none, rec2 = self.P.pull(since="2026-11-19 00:00")
        self.assertEqual(rec2["calls"], 0)
        small, rec3 = self.P.pull(quality="full", max_bytes=200)
        self.assertTrue(rec3["truncated"]); self.assertLessEqual(len(small.encode()), 400)
        pulls = (self.home / "pulls.jsonl").read_text().splitlines()
        self.assertEqual(len(pulls), 4)

    def test_pull_with_empty_index_is_a_gap_not_an_error(self):
        text, rec = self.P.pull()
        self.assertIn("index is empty", text)

    def test_prefs(self):
        p = self.P.set_prefs(["default_quality=standard", "pull_mode=every_n_calls", "every_n_calls=2"])
        self.assertEqual(p["default_quality"], "standard")
        with self.assertRaises(SystemExit):
            self.P.set_prefs(["auto_inject=true"])
        with self.assertRaises(SystemExit):
            self.P.set_prefs(["default_quality=ultra"])
        self.assertFalse(self.P.load_prefs()["auto_inject"])
        self.P.build_index()
        is_due, msg = self.P.due()
        self.assertFalse(is_due)  # 1 new call, needs 2
        self.assertIn("advisory", msg)

    def test_audit_flags_echo_in_a_context_file_and_passes_clean_one(self):
        bad = Path(self.tmp.name) / "digest.txt"
        bad.write_text("2026-11-18 9:00:06 AM MST Drayden: " + ECHO + "\n")
        good = Path(self.tmp.name) / "clean.txt"
        good.write_text("2026-11-18 9:00:12 AM MST Drayden: Great, then let's move on to the next item.\n")
        rep = {Path(r["file"]).name: r for r in self.P.audit_context([str(bad), str(good)])}
        self.assertEqual(rep["digest.txt"]["echo_attributed_to_drayden"], 1)
        self.assertEqual(rep["clean.txt"]["echo_attributed_to_drayden"], 0)


if __name__ == "__main__":
    unittest.main()
