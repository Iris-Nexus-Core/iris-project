#!/usr/bin/env python3
"""On/off tests for epicenter close-and-snapshot. Temp folders only."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import importlib.util as _ilu
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
sys.path.insert(0, str(PROJECT_ROOT)); sys.path.insert(0, str(PROJECT_ROOT / "core"))  # Stage 7: trunk scripts live in core/
sys.path.insert(0, str(PROJECT_ROOT / "jobs" / "epicenter-lifecycle"))

import epicenter as ep  # noqa: E402
import close_and_snapshot as cas  # noqa: E402


class CloseAndSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.d = d
        (d / "relay").mkdir()
        (d / "cmap.json").write_text(json.dumps({"entries": []}))
        (d / "closed.json").write_text(json.dumps({"call_id": "aaaaaaaa"}))
        self.snap = d / "snapshots"
        self.gaps = d / "gaps"
        self.snap.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "EPICENTER_PATH": str(d / "hot/epicenter.md"),
            "EPICENTER_LEDGER": str(d / "warm/epicenter_ledger.jsonl"),
            "EPICENTER_CLOSED": str(d / "closed.json"),
            "EPICENTER_RELAY_DIR": str(d / "relay"),
            "EPICENTER_CONTEXT_MAP": str(d / "cmap.json"),
        })
        self.env.start()
        self.buf = d / "hot/epicenter.md"
        self.cfg_off = {
            "epicenter_package_snapshot_at_close": False,
            "snapshot_dir": str(self.snap),
            "gap_dir": str(self.gaps),
        }
        self.cfg_on = dict(self.cfg_off, epicenter_package_snapshot_at_close=True)
        self.cfg_path_off = d / "off.json"
        self.cfg_path_on = d / "on.json"
        self.cfg_path_off.write_text(json.dumps(self.cfg_off))
        self.cfg_path_on.write_text(json.dumps(self.cfg_on))

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def _open_with_turn(self, call="abcdef12", text="hello from the call"):
        ep.main(["open", "--call", call, "--quiet"])
        ep.main(["turn", "--call", call, "--in", text, "--quiet"])

    def test_off_matching_buffer_does_not_close_or_package(self):
        self._open_with_turn()
        before = self.buf.read_text()
        rc = cas.main(["--config", str(self.cfg_path_off), "abcdef12"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.buf.read_text(), before)
        self.assertEqual(ep.parse_buffer(self.buf.read_text())["state"], "live")
        self.assertFalse((self.snap / "snapshot_abcdef12.txt").exists())
        self.assertFalse((self.gaps / "gap-abcdef12.txt").exists())

    def test_off_mismatch_does_not_write_gap_or_close_other_buffer(self):
        self._open_with_turn("11111111", "other call")
        before = self.buf.read_text()
        rc = cas.main(["--config", str(self.cfg_path_off), "abcdef12"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.buf.read_text(), before)
        self.assertEqual(ep.parse_buffer(self.buf.read_text())["call"], "11111111")
        self.assertFalse((self.gaps / "gap-abcdef12.txt").exists())
        self.assertFalse((self.snap / "snapshot_abcdef12.txt").exists())

    def test_on_matching_buffer_closes_and_packages(self):
        self._open_with_turn("abcdef12", "keep this line")
        rc = cas.main(["--config", str(self.cfg_path_on), "abcdef12"])
        self.assertEqual(rc, 0)
        b = ep.parse_buffer(self.buf.read_text())
        self.assertEqual(b["call"], "abcdef12")
        self.assertEqual(b["state"], "closed")
        source = self.snap / "source_epicenter_abcdef12.md"
        snap = self.snap / "snapshot_abcdef12.txt"
        self.assertTrue(source.is_file())
        self.assertTrue(snap.is_file())
        raw = source.read_text()
        self.assertIn("keep this line", raw)
        self.assertIn("state closed", raw)
        packed = snap.read_text()
        self.assertIn("keep this line", packed)
        self.assertIn("BEGIN EPICENTER SNAPSHOT", packed)
        self.assertIn("Center-point recovery", packed)
        self.assertNotIn("Caution:", packed)
        sys.path.insert(0, str(PROJECT_ROOT / "jobs" / "call-start-watcher"))
        import call_start_watcher as csw
        latest = csw.latest_snapshot(self.snap, except_call="ffffff01")
        self.assertEqual(latest, snap)

    def test_on_mismatch_records_gap_and_leaves_other_buffer(self):
        self._open_with_turn("11111111", "do not close me")
        before = self.buf.read_text()
        rc = cas.main(["--config", str(self.cfg_path_on), "abcdef12"])
        self.assertEqual(rc, 2)
        self.assertEqual(self.buf.read_text(), before)
        self.assertEqual(ep.parse_buffer(self.buf.read_text())["call"], "11111111")
        self.assertEqual(ep.parse_buffer(self.buf.read_text())["state"], "live")
        gap = self.gaps / "gap-abcdef12.txt"
        self.assertTrue(gap.is_file())
        self.assertIn("11111111", gap.read_text())
        self.assertFalse((self.snap / "snapshot_abcdef12.txt").exists())

    def test_live_config_ships_off(self):
        live = json.loads((PROJECT_ROOT / "jobs/epicenter-lifecycle/config.json").read_text())
        self.assertIs(live.get("epicenter_package_snapshot_at_close"), False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
