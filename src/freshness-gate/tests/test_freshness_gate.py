"""Tests for freshness_gate.py. Temp fixtures only; never touches the real ai-memory files."""
import hashlib, io, json, os, sys, tempfile, unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import freshness_gate as fg

NOW = datetime(2026, 11, 17, 6, 0, 0)
GOOD_HOT = ("# HOT_START\n- start_view: call start continuity | box Read ai-memory/hot/HOT_START.txt, then "
            "hot/near_field_digest.txt | text ~8 KB | hot_window_start.txt (~33 KB) only on demand\n")
# The pre-2026-11-18 pointer (PC copies); H3 now fails it.
PC_HOT = ("# HOT_START\n- start_view: call start continuity | PC Read context\\HOT_START.txt, then "
          "context\\near_field_digest.txt | text ~8 KB | hot_window_start.txt (~33 KB) only on demand\n")
OLD_HOT = ("# HOT_START\n- start_view: call start continuity | PC Read context\\hot_window_start.txt | "
           "text ~27 KB: header, newest ~24 KB turns, thin index | full hot_window.txt only on demand\n")


def digest(call="call-2026-11-17-05.txt", built="2026-11-17 5:52:13 AM MST", pad=3000):
    return (f"# Near-Field Summary Map v1 - digest\n# Built: {built}\n# Current call log: {call}, 789 turns\n"
            + "x" * pad + "\n")


class Fixture:
    def __init__(self, td, *, dig=None, hot=GOOD_HOT, calls=None, summaries=None, closed=None):
        self.d = Path(td)
        self.paths = {k: self.d / n for k, n in [("digest", "near_field_digest.pc.txt"), ("hot_start", "HOT_START.txt"),
                      ("manifest", "MANIFEST.jsonl"), ("summaries", "SUMMARIES.md"), ("last_closed", "last_call_closed.json")]}
        if dig is not None:
            self.paths["digest"].write_text(dig)
        if hot is not None:
            self.paths["hot_start"].write_text(hot)
        calls = calls if calls is not None else [("call-2026-11-17-04.txt", "final", "2026-11-17 3:21:39 AM MST"),
                                                 ("call-2026-11-17-05.txt", "final", "2026-11-17 5:46:46 AM MST")]
        self.paths["manifest"].write_text("".join(json.dumps({"name": n, "kind": k, "call_end": e}) + "\n" for n, k, e in calls))
        summaries = summaries if summaries is not None else [("call-2026-11-17-05.txt", "2026-11-17 4:33:29 AM", "2026-11-17 5:46:46 AM")]
        self.paths["summaries"].write_text("# SUMMARIES\n" + "".join(f"\n## {n} | {s} MST to {e} MST\n- body\n" for n, s, e in summaries))
        closed = closed if closed is not None else {"call_id": "98d00c8e", "log": "call-2026-11-17-05.txt", "ended_at": "2026-11-17 5:47:07 AM MST"}
        self.paths["last_closed"].write_text(json.dumps(closed))

    def argv(self, *extra):
        a = []
        for k, p in self.paths.items():
            a += ["--" + k.replace("_", "-"), str(p)]
        if not any(str(x).startswith("--call-start-files") for x in extra):
            a += ["--call-start-files", "none"]  # hermetic: R1 extra files only where a test sets them
        return a + list(extra)

    def snapshot(self):
        return {k: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for k, p in self.paths.items() if p.exists()}


def run(fx, *extra):
    out, err = io.StringIO(), io.StringIO()
    code = fg.run(fx.argv(*extra), now=NOW, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


class FreshnessGateTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def fx(self, **kw):
        kw.setdefault("dig", digest())
        return Fixture(self.td.name, **kw)

    # fresh
    def test_fresh_is_ok_exit_0(self):
        code, out, err = run(self.fx())
        self.assertEqual(code, 0, out)
        self.assertIn("FRESHNESS GATE: OK", out)
        self.assertEqual(err, "")

    def test_fresh_with_matching_pc_sha_and_size(self):
        d = digest()
        fx = self.fx(dig=d)
        code, out, _ = run(fx, "--expect-sha", hashlib.sha256(d.encode()).hexdigest().upper(), "--expect-size", str(len(d.encode())))
        self.assertEqual(code, 0, out)
        self.assertNotIn("WARN [X1]", out)

    # stale by time / sequence
    def test_stale_names_older_call_than_manifest(self):
        code, out, err = run(self.fx(dig=digest(call="call-2026-11-17-04.txt", built="2026-11-17 3:25:00 AM MST")))
        self.assertEqual(code, 1)
        self.assertIn("[D4]", out)
        self.assertIn("call-2026-11-17-05.txt is a newer secured call log", out)
        self.assertIn("FRESHNESS GATE: STALE", err)

    def test_stale_two_days_like_nov15_incident(self):
        calls = [("call-2026-11-15-03.txt", "final", "2026-11-15 3:44:17 AM MST"),
                 ("call-2026-11-17-01.txt", "final", "2026-11-17 12:33:18 AM MST")]
        fx = self.fx(dig=digest(call="call-2026-11-15-03.txt", built="2026-11-15 3:45:00 AM MST"), hot=OLD_HOT, calls=calls,
                     summaries=[("call-2026-11-17-01.txt", "2026-11-17 12:13:07 AM", "2026-11-17 12:33:18 AM")],
                     closed={"call_id": "aaaaaaaa", "log": "call-2026-11-17-01.txt", "ended_at": "2026-11-17 12:33:30 AM MST"})
        code, out, _ = run(fx)
        self.assertEqual(code, 1)
        for tag in ("[D4]", "[D6]", "[H2]"):
            self.assertIn(tag, out)

    def test_stale_behind_summaries_only(self):
        fx = self.fx(summaries=[("call-2026-11-17-05.txt", "2026-11-17 4:33:29 AM", "2026-11-17 5:46:46 AM"),
                                ("call-2026-11-17-06.txt", "2026-11-17 9:00:00 AM", "2026-11-17 9:30:00 AM")])
        code, out, _ = run(fx)
        self.assertEqual(code, 1)
        self.assertIn("SUMMARIES.md already has call-2026-11-17-06.txt", out)

    def test_stale_partial_newer_log_counts(self):
        calls = [("call-2026-11-17-05.txt", "final", "2026-11-17 5:46:46 AM MST"), ("call-2026-11-17-06.txt", "partial", None)]
        code, out, _ = run(self.fx(calls=calls))
        self.assertEqual(code, 1)
        self.assertIn("call-2026-11-17-06.txt", out)

    def test_numeric_sequence_order(self):
        calls = [("call-2026-11-17-99.txt", "final", "2026-11-17 5:00:00 AM MST"), ("call-2026-11-17-100.txt", "final", "2026-11-17 5:46:46 AM MST")]
        fx = self.fx(dig=digest(call="call-2026-11-17-99.txt"), calls=calls, summaries=[],
                     closed={"log": "call-2026-11-17-99.txt", "ended_at": "2026-11-17 5:00:00 AM MST"})
        code, out, _ = run(fx)
        self.assertEqual(code, 1)
        self.assertIn("call-2026-11-17-100.txt is a newer", out)

    # missing
    def test_missing_digest_exit_2(self):
        code, out, err = run(Fixture(self.td.name, dig=None))
        self.assertEqual(code, 2)
        self.assertIn("DIGEST MISSING", out)
        self.assertIn("FRESHNESS GATE: MISSING", err)

    def test_malformed_digest_exit_2(self):
        code, out, _ = run(self.fx(dig="no header here\n" * 200))
        self.assertEqual(code, 2)
        self.assertIn("DIGEST MALFORMED", out)

    def test_missing_hot_start_exit_2(self):
        code, out, _ = run(self.fx(hot=None))
        self.assertEqual(code, 2)
        self.assertIn("HOT_START MISSING", out)

    # wrong pointer
    def test_wrong_pointer_old_view(self):
        code, out, _ = run(self.fx(hot=OLD_HOT))
        self.assertEqual(code, 1)
        self.assertIn("points at the old view (hot_window_start.txt)", out)

    def test_pointer_line_absent(self):
        code, out, _ = run(self.fx(hot="# HOT_START\n- something else\n"))
        self.assertEqual(code, 1)
        self.assertIn("no 'start_view:' line", out)

    def test_hot_start_over_cap_fails_and_near_cap_warns(self):
        code, out, _ = run(self.fx(hot=GOOD_HOT + "y" * 13100))
        self.assertEqual(code, 1)
        self.assertIn("over its 13000 B cap", out)
        code, out, _ = run(self.fx(hot=GOOD_HOT + "y" * (12500 - len(GOOD_HOT))))
        self.assertEqual(code, 0)
        self.assertIn("WARN [H1]", out)

    # hash mismatch
    def test_hash_mismatch_with_pc_copy(self):
        fx = self.fx()
        pc = Path(self.td.name) / "pc_copy.txt"
        pc.write_text(digest(built="2026-11-17 5:53:00 AM MST"))
        code, out, _ = run(fx, "--pc-copy", str(pc))
        self.assertEqual(code, 1)
        self.assertIn("box copy and PC copy DIFFER", out)

    def test_hash_mismatch_expect_sha(self):
        code, out, _ = run(self.fx(), "--expect-sha", "0" * 64)
        self.assertEqual(code, 1)
        self.assertIn("does not match the PC-reported sha256", out)

    def test_size_mismatch_expect_size(self):
        code, out, _ = run(self.fx(), "--expect-size", "12")
        self.assertEqual(code, 1)
        self.assertIn("the PC reported 12 B", out)

    def test_identical_pc_copy_ok(self):
        d = digest()
        fx = self.fx(dig=d)
        pc = Path(self.td.name) / "pc_copy.txt"
        pc.write_text(d)
        code, out, _ = run(fx, "--pc-copy", str(pc))
        self.assertEqual(code, 0, out)

    # built before call end
    def test_built_before_call_end_manifest(self):
        code, out, _ = run(self.fx(dig=digest(built="2026-11-17 5:40:00 AM MST")))
        self.assertEqual(code, 1)
        self.assertIn("BUILT BEFORE THE CALL ENDED", out)

    def test_built_before_close_flag_end(self):
        # manifest end 5:46:46, close flag 5:47:07; built 5:47:00 sits between them
        code, out, _ = run(self.fx(dig=digest(built="2026-11-17 5:47:00 AM MST")))
        self.assertEqual(code, 1)
        self.assertIn("last_call_closed ended_at", out)

    # other
    def test_size_out_of_range(self):
        code, out, _ = run(self.fx(dig=digest(pad=10)))
        self.assertEqual(code, 1)
        self.assertIn("[D3]", out)

    def test_future_built_time(self):
        code, out, _ = run(self.fx(dig=digest(built="2026-11-18 5:52:13 AM MST")))
        self.assertEqual(code, 1)
        self.assertIn("[T1]", out)

    def test_dry_run_always_exit_0_and_states_code(self):
        code, out, _ = run(self.fx(hot=OLD_HOT), "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("(dry run: would exit 1)", out)

    def test_read_only_fixtures_unchanged(self):
        fx = self.fx(hot=OLD_HOT)
        before = fx.snapshot()
        files_before = sorted(os.listdir(self.td.name))
        run(fx)
        run(fx, "--dry-run")
        self.assertEqual(before, fx.snapshot())
        self.assertEqual(files_before, sorted(os.listdir(self.td.name)))

    def test_source_has_no_write_calls(self):
        src = (Path(__file__).resolve().parents[1] / "freshness_gate.py").read_text()
        for bad in ("write_text", "write_bytes", "\"w\"", "'w'", "\"a\"", "unlink", "rename(", "shutil", "subprocess", "urllib", "socket"):
            self.assertNotIn(bad, src, bad)


class ReadLimitTests(unittest.TestCase):
    """R1: every call-start file must fit one Read (self-heal SHL-001)."""
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def fx(self, **kw):
        kw.setdefault("dig", digest())
        return Fixture(self.td.name, **kw)

    @staticmethod
    def lines_text(n, width=100):
        return "".join("z" * width + "\n" for _ in range(n))

    def test_rendered_size_matches_read_format(self):
        size, lines = fg.rendered_size(b"ab\ncd\n")
        self.assertEqual(size, 2 * (7 + 2 + 1))
        self.assertEqual(len(lines), 2)

    def test_hot_start_under_raw_cap_but_over_read_limit_fails(self):
        # 12,900 raw bytes in 1,290 short lines render far past 13,800: the raw cap alone is not enough
        hot = GOOD_HOT + "".join("q" * 9 + "\n" for _ in range((12900 - len(GOOD_HOT)) // 10))
        code, out, _ = run(self.fx(hot=hot))
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL [R1] HOT_START renders to", out)

    def test_digest_over_read_limit_fails(self):
        d = digest() + self.lines_text(140)
        code, out, _ = run(self.fx(dig=d))
        self.assertIn("FAIL [R1] digest renders to", out)
        self.assertEqual(code, 1)

    def test_other_call_start_file_over_limit_warns_with_pages(self):
        big = Path(self.td.name) / "HOLISM_PRINCIPLE.md"
        big.write_text(self.lines_text(200))
        small = Path(self.td.name) / "BELIEF_LAYER.md"
        small.write_text(self.lines_text(20))
        code, out, _ = run(self.fx(), "--call-start-files", f"{big},{small}")
        self.assertEqual(code, 0, out)
        self.assertIn("WARN [R1] HOLISM_PRINCIPLE.md renders to", out)
        self.assertIn("offset 1 limit", out)
        self.assertNotIn("BELIEF_LAYER.md renders", out)

    def test_page_plan_pages_each_fit(self):
        lines = ["w" * 150] * 300
        pages = fg.page_plan(lines)
        self.assertGreater(len(pages), 1)
        self.assertEqual(sum(n for _, n in pages), 300)
        for o, n in pages:
            size = sum(len(f"{i:6d}|") + 151 for i in range(o, o + n))
            self.assertLessEqual(size, fg.PAGE_BUDGET)

    def test_missing_extra_file_warns(self):
        code, out, _ = run(self.fx(), "--call-start-files", str(Path(self.td.name) / "nope.md"))
        self.assertEqual(code, 0)
        self.assertIn("call-start file not found", out)

    def test_default_list_covers_holism_and_behavioral(self):
        names = {p.name for p in fg.CALL_START_FILES}
        self.assertTrue({"HOLISM_PRINCIPLE.md", "BEHAVIORAL_LAYER.md", "IDENTITY_CORE.md"} <= names)


class BoxCanonicalTests(unittest.TestCase):
    """2026-11-18: box digest is canonical; call start reads the box copies; relay-built digests name relay-<id8>."""
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    SUMS = [("call-2026-11-17-05.txt", "2026-11-17 4:33:29 AM", "2026-11-17 5:46:46 AM"),
            ("relay-363fb48f", "2026-11-17 5:50:00 AM", "2026-11-17 5:55:00 AM")]
    RELAY_CLOSED = {"call_id": "363fb48f", "log": "relay-363fb48f", "ended_at": "2026-11-17 5:55:00 AM MST"}

    def test_pc_start_view_fails_h3(self):
        code, out, _ = run(Fixture(self.td.name, dig=digest(), hot=PC_HOT))
        self.assertEqual(code, 1, out); self.assertIn("FAIL [H3]", out)

    def test_box_start_view_passes(self):
        code, out, _ = run(Fixture(self.td.name, dig=digest()))
        self.assertEqual(code, 0, out); self.assertNotIn("[H3]", out); self.assertNotIn("[X1]", out)

    def test_relay_digest_newest_ok(self):
        fx = Fixture(self.td.name, dig=digest(call="relay-363fb48f", built="2026-11-17 5:56:00 AM MST"),
                     summaries=self.SUMS, closed=self.RELAY_CLOSED)
        code, out, _ = run(fx)
        self.assertEqual(code, 0, out)

    def test_pc_digest_after_relay_close_fails_d6(self):
        fx = Fixture(self.td.name, dig=digest(), summaries=self.SUMS, closed=self.RELAY_CLOSED)
        code, out, _ = run(fx)
        self.assertEqual(code, 1, out); self.assertIn("FAIL [D6]", out)

    def test_relay_digest_older_than_pc_log_fails_d4(self):
        sums = [("relay-363fb48f", "2026-11-17 3:30:00 AM", "2026-11-17 3:35:00 AM")] + self.SUMS[:1]
        fx = Fixture(self.td.name, dig=digest(call="relay-363fb48f", built="2026-11-17 5:56:00 AM MST"), summaries=sums)
        code, out, _ = run(fx)
        self.assertEqual(code, 1, out); self.assertIn("FAIL [D4]", out)

    def test_relay_digest_built_before_end_fails_d5(self):
        fx = Fixture(self.td.name, dig=digest(call="relay-363fb48f", built="2026-11-17 5:52:00 AM MST"),
                     summaries=self.SUMS, closed=self.RELAY_CLOSED)
        code, out, _ = run(fx)
        self.assertEqual(code, 1, out); self.assertIn("FAIL [D5]", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
