#!/usr/bin/env python3
"""HOT_START overflow buffer (Drayden, 2026-11-18 1:59 PM MST): trims go verbatim to hot/HOT_OVERFLOW.md, never dropped;
Philosophical threads are never collapsed. Runs in a temp hot/ dir; the live ai-memory is never touched.
Run: python3 /workspace/iris/tests/test_hot_overflow.py -v"""
import json, os, sys, tempfile, unittest
from pathlib import Path

import importlib.util as _ilu  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
sys.path.insert(0, str(PROJECT_ROOT)); sys.path.insert(0, str(PROJECT_ROOT / "core"))  # Stage 7: trunk scripts live in core/
import hot_tables as h

PHIL = "### Philosophical threads\n" + "".join(f"- thought {i}: \"words can mean something\" ({i})\n" for i in range(8))


class Overflow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.hot = Path(self.tmp.name)
        self._hot, self._cont = h.HOT, h.continuity
        h.HOT = self.hot; h.continuity = lambda: ("", [])
        os.environ.pop("HOT_TABLES_OUT", None)
        (self.hot / "pointers.json").write_text(json.dumps({"entries": [{"n": "core_identity", "kind": "core", "v": "core file"}]}))
        (self.hot / "server_calls.json").write_text(json.dumps({"entries": [{"n": "start_view", "job": "start", "call": "near_field_digest.txt"},
                                                                           {"n": "hot_build", "job": "rebuild", "call": "hot_tables.py build"}]}))
        (self.hot / "tool_patterns.json").write_text(json.dumps({"entries": [{"n": "ps_quoting", "shape": "PS", "lesson": "TOOLROW-" + "q" * 1200, "ev": "e"}]}))
        (self.hot / "present_shape.md").write_text("## PRESENT SHAPE\n- Open now: x\n")
        self.wwa = self.hot / "where_we_are.md"
        self.wwa.write_text("## WHERE WE ARE\n### Open threads\n- keep me\n- move me: old status\n" + PHIL + "### Next call\n- n1\n")

    def tearDown(self):
        h.HOT, h.continuity = self._hot, self._cont
        self.tmp.cleanup()

    def test_append_only_and_dedupe(self):
        self.assertTrue(h.overflow_append("A > b", "first piece"))
        before = h.overflow_path().read_bytes()
        self.assertFalse(h.overflow_append("A > b", "first piece"))          # same body: nothing written
        self.assertEqual(h.overflow_path().read_bytes(), before)
        self.assertTrue(h.overflow_append("C > d", "## looks like a heading"))
        after = h.overflow_path().read_bytes()
        self.assertTrue(after.startswith(before))                           # earlier blocks untouched
        self.assertEqual(h.overflow_stats()[1], 2)                          # fenced heading is not counted as a block
        t = after.decode()
        self.assertIn("| from: C > d | sha ", t); self.assertIn("```text\n## looks like a heading\n```", t)

    def test_pointer_line_only_when_buffer_exists(self):
        self.assertNotIn("HOT_OVERFLOW.md (", h.render())
        h.overflow_append("X", "y")
        t = h.render()
        self.assertIn("- overflow: AM:hot/HOT_OVERFLOW.md (", t)
        # in START HERE (2026-11-28 load-in redesign: present shape is no longer embedded; START HERE still precedes the rest)
        self.assertLess(t.find("- overflow:"), t.find("## STANDING RULES"))

    def test_move_wwa_is_verbatim_and_removes_source_line(self):
        h.move_wwa("Open threads", "move me")
        self.assertNotIn("move me", self.wwa.read_text())
        self.assertIn("- keep me", self.wwa.read_text())
        self.assertIn("```text\n- move me: old status\n```", h.overflow_path().read_text())
        with self.assertRaises(SystemExit):
            h.move_wwa("Open threads", "no such text")

    def test_philosophical_never_collapsed_and_collapsed_rows_go_to_buffer(self):
        lim = h.START_LIMIT
        try:
            full = len(h.render().encode())
            h.START_LIMIT = full - 50                                       # forces the "tools" collapse
            h.build()
        finally:
            h.START_LIMIT = lim
        t = (self.hot / "HOT_START.txt").read_text()
        self.assertIn(PHIL.strip(), t)                                      # kept whole
        self.assertNotIn("TOOLROW-", t)                                     # collapsed out of HOT_START...
        self.assertIn("TOOLROW-", h.overflow_path().read_text())            # ...but recorded verbatim in the buffer
        self.assertIn("- overflow: AM:hot/HOT_OVERFLOW.md", t)

    def test_refuses_rather_than_collapsing_philosophical(self):
        lim = h.START_LIMIT
        try:
            h.START_LIMIT = 200
            with self.assertRaises(SystemExit) as cm:
                h.build()
        finally:
            h.START_LIMIT = lim
        self.assertIn("Philosophical threads are never collapsed", str(cm.exception))
        self.assertFalse((self.hot / "HOT_START.txt").exists())

    def test_staging_build_does_not_write_buffer(self):
        lim = h.START_LIMIT
        os.environ["HOT_TABLES_OUT"] = str(self.hot / "stage.txt")
        try:
            h.START_LIMIT = len(h.render().encode()) - 50
            h.build()
        finally:
            h.START_LIMIT = lim; os.environ.pop("HOT_TABLES_OUT")
        self.assertFalse(h.overflow_path().exists())


class PointerSplit(unittest.TestCase):
    """pointers.json over 4,096 B spills its tail into pointers.ext.json; load() merges; core/identity stay in the main file."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.hot = Path(self.tmp.name)
        self._hot = h.HOT; h.HOT = self.hot

    def tearDown(self):
        h.HOT = self._hot; self.tmp.cleanup()

    def entries(self):
        es = [{"n": "identity", "kind": "path", "v": "IDENTITY_CORE.md"}]
        es += [{"n": f"rule{i}", "kind": "rule", "v": "r" * 300} for i in range(14)]
        es += [{"n": "core_identity", "kind": "core", "v": "Iris_Core_Identity_v1.md"}]
        return es

    def test_split_roundtrip_and_pins(self):
        es = self.entries()
        n = h.dump("pointers", {"table": "pointers", "entries": es})
        main = json.loads((self.hot / "pointers.json").read_text()); ext = json.loads((self.hot / "pointers.ext.json").read_text())
        self.assertLessEqual(n, h.LIMIT); self.assertLessEqual(len((self.hot / "pointers.ext.json").read_bytes()), h.LIMIT)
        names = [e["n"] for e in main["entries"]]
        self.assertIn("identity", names); self.assertIn("core_identity", names)      # core_gate reads these from pointers.json
        self.assertTrue(ext["entries"])
        self.assertEqual([e["n"] for e in h.load("pointers")["entries"] if e["kind"] == "rule"], [f"rule{i}" for i in range(14)])  # order kept

    def test_set_entry_through_split_and_no_side_file_when_small(self):
        h.dump("pointers", {"table": "pointers", "entries": self.entries()[:2]})
        self.assertFalse((self.hot / "pointers.ext.json").exists())
        h.dump("pointers", {"table": "pointers", "entries": self.entries()})
        h.set_entry("pointers", "rule13", ["v=changed"])
        self.assertEqual(next(e for e in h.load("pointers")["entries"] if e["n"] == "rule13")["v"], "changed")
        h.dump("pointers", {"table": "pointers", "entries": self.entries()[:2]})   # shrinks: side file kept, emptied, not deleted
        self.assertEqual(json.loads((self.hot / "pointers.ext.json").read_text())["entries"], [])
        self.assertEqual(len(h.load("pointers")["entries"]), 2)


if __name__ == "__main__":
    unittest.main()
