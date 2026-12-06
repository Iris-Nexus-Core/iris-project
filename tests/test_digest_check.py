"""Tests for archive_call.digest_check (near-field digest close-out step). Temp files only; the real archive is read, never written."""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "core"))  # Stage 7: trunk scripts live in core/
import archive_call as ac  # noqa: E402

BODY = "\n## Near-field: latest 30 turns, verbatim\n" + ("2026-11-17 2:23:10 AM MST Drayden: line\n" * 60)


def digest(call, built):
    return f"# Near-Field Summary Map v1 - digest (stand-in for hot_window_start.txt)\n# Built: {built} MST\n# Current call log: {call}, 10 turns after removing echo lines\n" + BODY


ROWS = [
    {"name": "call-2026-11-17-01.txt", "kind": "final", "call_end": "2026-11-17 12:33:18 AM MST"},
    {"name": "call-2026-11-17-02.txt", "kind": "final", "call_end": "2026-11-17 2:40:00 AM MST"},
    {"name": "call-2026-11-17-02.txt", "kind": "partial", "call_end": "2026-11-17 2:20:00 AM MST"},
]


class DigestCheckTests(unittest.TestCase):
    def run_check(self, text, rows=ROWS):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "near_field_digest.pc.txt"
            if text is not None:
                f.write_text(text, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = ac.digest_check(str(f), rows=rows)
            return rc, out.getvalue()

    def test_ok_after_call_end(self):
        rc, out = self.run_check(digest("call-2026-11-17-02.txt", "2026-11-17 2:45:01 AM"))
        self.assertEqual(rc, 0, out); self.assertIn("digest-check: OK", out)

    def test_stale_older_call(self):
        rc, out = self.run_check(digest("call-2026-11-15-03.txt", "2026-11-15 3:45:16 AM"))
        self.assertEqual(rc, 1, out); self.assertIn("is newer", out)

    def test_stale_built_before_end(self):
        rc, out = self.run_check(digest("call-2026-11-17-02.txt", "2026-11-17 2:27:31 AM"))
        self.assertEqual(rc, 1, out); self.assertIn("built before", out)

    def test_pm_vs_am_ordering(self):
        rows = [{"name": "call-2026-11-17-05.txt", "kind": "final", "call_end": "2026-11-17 11:59:00 AM MST"}]
        rc, out = self.run_check(digest("call-2026-11-17-05.txt", "2026-11-17 12:01:00 PM"), rows)
        self.assertEqual(rc, 0, out)

    def test_partial_only_newest_is_ok_if_named(self):
        rows = [{"name": "call-2026-11-18-01.txt", "kind": "partial", "call_end": "2026-11-18 1:00:00 AM MST"}]
        rc, out = self.run_check(digest("call-2026-11-18-01.txt", "2026-11-18 12:30:00 AM"), rows)
        self.assertEqual(rc, 0, out)

    def test_missing(self):
        rc, out = self.run_check(None)
        self.assertEqual(rc, 2); self.assertIn("MISSING", out)

    def test_malformed(self):
        rc, out = self.run_check("no header here\n" * 200)
        self.assertEqual(rc, 2); self.assertIn("MALFORMED", out)

    def test_too_small(self):
        rc, out = self.run_check("# Built: 2026-11-17 2:45:01 AM MST\n# Current call log: call-2026-11-17-02.txt, 1\n")
        self.assertEqual(rc, 1); self.assertIn("outside 1-16 KB", out)


class RelayDigestCheckTests(unittest.TestCase):
    """Box-built digest (2026-11-18): a phone/Android call with no PC log names relay-<id8>."""
    def run_check(self, text, rows=ROWS, lc=None, relay=None):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "near_field_digest.txt"
            f.write_text(text, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = ac.digest_check(str(f), rows=rows, last_closed=lc, relay_ends=relay or {})
            return rc, out.getvalue()

    def test_relay_newer_than_pc_ok(self):
        from datetime import datetime
        rc, out = self.run_check(digest("relay-363fb48f", "2026-11-17 3:10:00 AM"),
                                 relay={"relay-363fb48f": datetime(2026, 11, 17, 3, 0, 0)})
        self.assertEqual(rc, 0, out)

    def test_relay_older_than_pc_stale(self):
        from datetime import datetime
        rc, out = self.run_check(digest("relay-363fb48f", "2026-11-17 3:10:00 AM"),
                                 relay={"relay-363fb48f": datetime(2026, 11, 17, 1, 0, 0)})
        self.assertEqual(rc, 1, out); self.assertIn("ended later", out)

    def test_relay_built_before_end_stale(self):
        from datetime import datetime
        rc, out = self.run_check(digest("relay-363fb48f", "2026-11-17 2:50:00 AM"),
                                 relay={"relay-363fb48f": datetime(2026, 11, 17, 3, 0, 0)})
        self.assertEqual(rc, 1, out); self.assertIn("built before", out)

    def test_pc_digest_stale_after_relay_close(self):
        lc = {"call_id": "363fb48f", "log": "relay-363fb48f", "ended_at": "2026-11-17 3:00:00 AM MST"}
        rc, out = self.run_check(digest("call-2026-11-17-02.txt", "2026-11-17 2:45:01 AM"), lc=lc)
        self.assertEqual(rc, 1, out); self.assertIn("closed later", out)

    def test_relay_same_call_as_pc_log_ok(self):
        """A covering official log of the same call does not make a relay digest stale (2026-11-23)."""
        from datetime import datetime
        rows = [{"name": "call-2026-11-20-14.txt", "kind": "final", "call_end": "2026-11-20 8:22:23 PM MST"}]
        lc = {"call_id": "455f0f29", "log": "call-2026-11-20-14.txt", "ended_at": "2026-11-20 8:24:06 PM MST"}
        rc, out = self.run_check(digest("relay-455f0f29", "2026-11-20 8:31:52 PM"),
                                 rows=rows, lc=lc,
                                 relay={"relay-455f0f29": datetime(2026, 11, 20, 20, 23, 22)})
        self.assertEqual(rc, 0, out); self.assertIn("digest-check: OK", out)


if __name__ == "__main__":
    unittest.main()
