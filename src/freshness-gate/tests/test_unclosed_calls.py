"""Tests for unclosed_calls.py and relay_closeout.py. Temp fixtures only, except one read-only replay of the
real Nov 17-18 miss (real MANIFEST, raw logs and relay records, the pre-close-out SUMMARIES backup)."""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import hashlib, io, json, os, shutil, sys, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
os.environ["RELAY_CLOSEOUT_NO_FLAG"] = "1"  # never touch the real close flag
import unclosed_calls as uc
import relay_closeout as rc
import archive_call as ac

REAL_T = Path(f"{PROJECT_ROOT}/ai-memory/transcripts")
REAL_RELAY = Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls")
OLD_SUMMARIES = sorted(Path(f"{PROJECT_ROOT}/backups").glob("closeout-2026-11-18-*/SUMMARIES.md"))
BASE_MS = 1795019008766  # 2026-11-18 9:23:28 AM MST


def relay(d, id8, start_ms, dur_ms, turns=(("user", "hello there"), ("assistant", "hi, I'm here"))):
    rec = {"callId": f"call-{id8}-0000", "startedAtMs": start_ms, "endedAtMs": start_ms + dur_ms,
           "durationMs": dur_ms, "ending": "hung-up",
           "turns": [{"id": str(i), "speaker": s, "text": t, "atMs": start_ms + 1000 * (i + 1)} for i, (s, t) in enumerate(turns)],
           "toolCalls": [{"id": "x", "name": "send_task", "argumentsJson": "{\"secret\": \"no\"}", "atMs": start_ms + 500}]}
    (d / f"call-{id8}-1111-2222.json").write_text(json.dumps(rec))


def log(t, name, start, end, bot=True, kind="final"):
    raw = t / ("raw" if kind == "final" else "raw/partial")
    raw.mkdir(parents=True, exist_ok=True)
    body = f"# Call capture log\n# Started {start}\n{start}  You: hello there friend\n"
    if bot:
        body += f"{end}  Bot: hi, I'm here\n"
    body += f"# Ended {end}\n"
    fn = (raw / name)
    fn.write_text(body)
    row = {"filename": str(fn.relative_to(t)), "name": name, "kind": kind, "bytes": len(body.encode()),
           "sha256": hashlib.sha256(body.encode()).hexdigest(), "call_start": start, "call_end": end}
    with open(t / "MANIFEST.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.t, self.r = self.tmp / "transcripts", self.tmp / "relay"
        (self.t / "summaries").mkdir(parents=True); self.r.mkdir()
        self.s = self.t / "summaries" / "SUMMARIES.md"; self.s.write_text("# SUMMARIES\n")
        self.cfg = self.tmp / "cfg.json"
        self.cfg.write_text(json.dumps({"since": "2026-11-15T10:00:00-07:00", "waivers": {}, "relay_waivers": {}}))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_uc(self, *extra):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = uc.main(["--config", str(self.cfg), "--relay-dir", str(self.r), "--transcripts", str(self.t), *extra])
        return code, buf.getvalue()


class UnclosedCalls(Base):
    def test_unclosed_relay_fails_then_closes(self):
        relay(self.r, "2de6b802", BASE_MS, 600000)
        code, out = self.run_uc()
        self.assertEqual(code, 1); self.assertIn("UNCLOSED relay call 2de6b802", out)
        self.s.write_text(self.s.read_text() + "\n## call-x.txt | a to b\n**Intent:** call 2de6b802\n")
        self.assertEqual(self.run_uc()[0], 0)

    def test_relay_before_since_ignored(self):
        relay(self.r, "ee60cbb5", BASE_MS - 4 * 86400000, 60000)
        self.assertEqual(self.run_uc()[0], 0)

    def test_final_log_without_block_fails(self):
        log(self.t, "call-2026-11-18-02.txt", "2026-11-18 9:23:39 AM MST", "2026-11-18 9:34:43 AM MST")
        code, out = self.run_uc()
        self.assertEqual(code, 1); self.assertIn("UNCLOSED PC log call-2026-11-18-02.txt", out)
        self.s.write_text(self.s.read_text() + "\n## call-2026-11-18-02.txt | a to b\n")
        self.assertEqual(self.run_uc()[0], 0)

    def test_mic_only_fragment_listed_not_failed_unless_strict(self):
        log(self.t, "call-2026-11-18-05.txt", "2026-11-18 9:52:05 AM MST", "2026-11-18 9:53:06 AM MST", bot=False)
        code, out = self.run_uc()
        self.assertEqual(code, 0); self.assertIn("FRAGMENT call-2026-11-18-05.txt", out)
        self.assertEqual(self.run_uc("--strict")[0], 1)

    def test_mic_only_log_inside_relay_call_is_not_a_fragment(self):
        relay(self.r, "2de6b802", BASE_MS, 600000)
        self.s.write_text("call 2de6b802\n")
        log(self.t, "call-2026-11-18-02.txt", "2026-11-18 9:24:00 AM MST", "2026-11-18 9:25:00 AM MST", bot=False)
        code, out = self.run_uc()
        self.assertEqual(code, 1); self.assertIn("relay overlap: 2de6b802", out)

    def test_waiver_printed_and_passes(self):
        log(self.t, "call-2026-11-18-03.txt", "2026-11-18 9:50:16 AM MST", "2026-11-18 9:50:53 AM MST")
        self.cfg.write_text(json.dumps({"since": "2026-11-15T10:00:00-07:00", "waivers": {"call-2026-11-18-03.txt": "test reason"}}))
        code, out = self.run_uc()
        self.assertEqual(code, 0); self.assertIn("WAIVED call-2026-11-18-03.txt: test reason", out)

    def test_partial_only_is_live_not_failure(self):
        log(self.t, "call-2026-11-18-04.txt", "2026-11-18 9:51:12 AM MST", "2026-11-18 9:51:29 AM MST", kind="partial")
        code, out = self.run_uc()
        self.assertEqual(code, 0); self.assertIn("LIVE call-2026-11-18-04.txt", out)

    def test_pc_list_unsecured_name_fails(self):
        pl = self.tmp / "pc.txt"; pl.write_text("call-2026-11-18-08.txt\r\ncall-2026-11-10-01.txt\r\nnot-a-log.txt\r\n")
        code, out = self.run_uc("--pc-list", str(pl))
        self.assertEqual(code, 1); self.assertIn("NOT SECURED call-2026-11-18-08.txt", out)
        self.assertNotIn("call-2026-11-10-01", out)

    def test_bad_config_exits_2(self):
        self.cfg.write_text("{")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.run_uc()[0], 2)

    @unittest.skipUnless(OLD_SUMMARIES and REAL_RELAY.exists(), "real archive not present")
    def test_replay_real_overnight_miss_is_caught(self):
        t = self.tmp / "real"; (t / "summaries").mkdir(parents=True)
        shutil.copy(REAL_T / "MANIFEST.jsonl", t / "MANIFEST.jsonl")
        (t / "raw").symlink_to(REAL_T / "raw")
        shutil.copy(OLD_SUMMARIES[0], t / "summaries" / "SUMMARIES.md")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = uc.main(["--relay-dir", str(REAL_RELAY), "--transcripts", str(t)])
        out = buf.getvalue()
        self.assertEqual(code, 1)
        for i in ("4dc4af9c", "f1bb41f1", "b9504860", "2de6b802"):
            self.assertIn(f"UNCLOSED relay call {i}", out)
        for n in ("17-19", "17-20", "18-01", "18-02"):
            self.assertIn(f"UNCLOSED PC log call-2026-11-{n}.txt", out)


class RelayCloseout(Base):
    def setUp(self):
        super().setUp()
        self.saved = (ac.ROOT, ac.MANIFEST, ac.SUMMARIES, rc.RELAY_DIR, rc.OUT_DIR)
        ac.ROOT, ac.MANIFEST, ac.SUMMARIES = self.t, self.t / "MANIFEST.jsonl", self.s
        rc.RELAY_DIR, rc.OUT_DIR = self.r, self.t / "relay"
        relay(self.r, "2de6b802", BASE_MS, 658000)

    def tearDown(self):
        ac.ROOT, ac.MANIFEST, ac.SUMMARIES, rc.RELAY_DIR, rc.OUT_DIR = self.saved
        super().tearDown()

    def q(self, fn, *a):
        with redirect_stdout(io.StringIO()):
            return fn(*a)

    def good(self):
        f = self.tmp / "s.txt"
        f.write_text("**Intent:** x\n**Decisions:** - y\n**Open threads:** - z\n**Feel of the call:** none\n**Side conversations:** none\n**Personal/contentious:** none")
        return str(f)

    def test_dump_is_readonly_hashed_and_never_overwritten(self):
        self.q(rc.cmd_dump, "2de6b802")
        p = rc.dump_path("2de6b802"); txt = p.read_text()
        self.assertIn("# Started 2026-11-18 9:23:28 AM MST", txt)
        self.assertIn("Drayden: hello there", txt); self.assertIn("Iris: hi, I'm here", txt)
        self.assertIn("[send_task]", txt); self.assertNotIn("secret", txt)  # tool arguments never dumped
        self.assertEqual(oct(p.stat().st_mode & 0o777), "0o444")
        self.q(rc.cmd_dump, "2de6b802")  # same bytes: fine
        os.chmod(p, 0o644); p.write_text("changed"); os.chmod(p, 0o444)
        with self.assertRaises(SystemExit):
            self.q(rc.cmd_dump, "2de6b802")

    def test_dump_from_transcript_text(self):
        f = self.tmp / "t.txt"; f.write_text("2026-11-18 9:23:40 AM MST  Drayden: hi\n2026-11-18 9:30:00 AM MST  Iris: yo\n")
        self.q(rc.cmd_dump, "aaaabbbb", str(f))
        self.assertEqual(rc.span("aaaabbbb"), ("2026-11-18 9:23:40 AM MST", "2026-11-18 9:30:00 AM MST"))

    def test_bad_id_refused(self):
        with self.assertRaises(SystemExit):
            rc.cmd_dump("2DE6B802x")

    def test_summary_requires_dump_and_fields(self):
        with self.assertRaises(SystemExit):
            self.q(rc.cmd_summary, "2de6b802", self.good())
        self.q(rc.cmd_dump, "2de6b802")
        bad = self.tmp / "b.txt"; bad.write_text("**Intent:** only")
        with self.assertRaises(SystemExit):
            self.q(rc.cmd_summary, "2de6b802", str(bad))

    def test_full_cycle_relay_then_topup(self):
        self.q(rc.cmd_dump, "2de6b802")
        self.q(rc.cmd_summary, "2de6b802", self.good())
        s = self.s.read_text()
        self.assertIn("## relay-2de6b802 | 2026-11-18 9:23:28 AM MST to 2026-11-18 9:34:26 AM MST", s)
        self.assertIn("relay-only, PC log pending", s)
        with self.assertRaises(SystemExit):  # append-only: no second relay block
            self.q(rc.cmd_summary, "2de6b802", self.good())
        code, out = self.run_uc()
        self.assertEqual(code, 0); self.assertIn("PENDING relay-2de6b802", out)
        self.assertEqual(self.run_uc("--strict")[0], 1)
        with self.assertRaises(SystemExit):  # PC log not secured yet
            self.q(rc.cmd_topup, "2de6b802", "call-2026-11-18-02.txt")
        log(self.t, "call-2026-11-18-02.txt", "2026-11-18 9:23:39 AM MST", "2026-11-18 9:34:43 AM MST")
        self.assertEqual(self.run_uc()[0], 1)  # the PC log is now here and needs its top-up
        before = self.s.read_text()
        self.q(rc.cmd_topup, "2de6b802", "call-2026-11-18-02.txt")
        after = self.s.read_text()
        self.assertTrue(after.startswith(before))  # append-only
        self.assertIn("- Top-up of relay-2de6b802:", after)
        self.assertEqual(self.run_uc("--strict")[0], 0)
        with self.assertRaises(SystemExit):
            self.q(rc.cmd_topup, "2de6b802", "call-2026-11-18-02.txt")
        self.assertEqual(self.q(rc.cmd_pending), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
