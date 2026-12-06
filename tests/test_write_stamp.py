"""Tests for core/write_stamp.py and the summary writers that use it (stale-summary fix, 2026-11-24 11:06 PM MST)."""
import importlib.util, re, sys, tempfile, time, unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))
import write_stamp as ws  # noqa: E402

STAMP = re.compile(r"Last written: (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) MST")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class TestHelper(unittest.TestCase):
    def test_now_is_real_phoenix_time(self):
        s = ws.now_mst()
        t = datetime.strptime(s[:-4], ws.FMT).replace(tzinfo=ZoneInfo("America/Phoenix")).timestamp()
        self.assertLess(abs(t - time.time()), 2.0)
        self.assertTrue(s.endswith(" MST"))

    def test_file_stamp_inserted_then_replaced_not_duplicated(self):
        t = ws.set_file_stamp("# Title\nbody\n", "x.py")
        self.assertEqual(t.split("\n")[1][:14], "Last written: ")
        t2 = ws.set_file_stamp(t, "x.py")
        self.assertEqual(t2.count("Last written:"), 1)

    def test_section_stamps(self):
        t = ws.stamp_sections("## H\n### A\n- a\n### B\n- b")
        self.assertEqual(t.count("Section last written:"), 2)
        self.assertEqual(ws.stamp_sections(t).count("Section last written:"), 2)
        one = ws.stamp_one_section("### A\n- a\n### B\n- b", "B")
        self.assertEqual(one.split("\n")[3][:21], "Section last written:")

    def test_parse(self):
        self.assertEqual(ws.parse("# " + ws.block_stamp("w"))[0], "block")
        self.assertEqual(ws.parse(ws.section_stamp())[0], "section")
        k, t, rest = ws.parse(ws.file_stamp("w", scope="partial: head"))
        self.assertEqual(k, "file"); self.assertIn("partial", rest)
        self.assertIsNone(ws.parse("Last written by hand"))


class TestWriters(unittest.TestCase):
    def test_digest_write_stamps_under_built(self):
        bd = _load("bd_test", ROOT / "ai-memory" / "build_digest.py")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "digest.txt"
            bd.write("# Title\n# Built: 2026-11-24 1:00:00 PM MST\n# Current call log: x\nbody\n", out)
            lines = out.read_text().splitlines()
            self.assertTrue(lines[2].startswith("# Last written: "), lines)
            self.assertTrue(lines[1].startswith("# Built: 2026-11-24 1:00:00 PM MST"))  # older header untouched

    def test_relay_closeout_append_stamps_new_block_only(self):
        rc = _load("rc_test", ROOT / "jobs" / "freshness-gate" / "relay_closeout.py")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "SUMMARIES.md"
            old = "## old | a to b\n- Summary appended: x\nold body\n"
            f.write_text(old)
            orig = rc.ac.SUMMARIES
            rc.ac.SUMMARIES = f
            try:
                rc.append("\n## relay-abcdef12 | s to e\n- Source: x\n\nbody\n\n---\n")
            finally:
                rc.ac.SUMMARIES = orig
            t = f.read_text()
            self.assertTrue(t.startswith(old))  # append-only: older bytes unchanged, no stamp added to them
            new = t[len(old):].split("\n")
            self.assertTrue(new[2].startswith("- Last written: ") and "block appended" in new[2], new)

    def test_epicenter_render_has_stamp_and_still_parses(self):
        ep = _load("ep_test", ROOT / "core" / "epicenter.py")
        b = ep.empty()
        txt = ep.render(b)
        self.assertTrue(txt.splitlines()[1].startswith("# Last written: "))
        self.assertEqual(ep.parse_buffer(txt)["call"], b["call"])


if __name__ == "__main__":
    unittest.main()
