#!/usr/bin/env python3
"""On/off tests for the mid-call snapshot due helper. Stdlib unittest."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

JOB = Path("/workspace/iris/jobs/closeout-buffer")
sys.path.insert(0, str(JOB))
import icb_lib as icb  # noqa: E402

HELPER = JOB / "snapshot_due_helper.py"


def temp_cfg(root: Path, **overrides) -> dict:
    cfg = icb.default_config()
    cfg["buffer_root"] = str(root)
    cfg["log_dir"] = str(root / "logs")
    cfg["run_dir"] = str(root / "run")
    cfg["pc_drop_dir"] = str(root / "pc-drop")
    cfg["enforce_last_call_closed"] = False
    cfg["last_call_closed_path"] = str(root / "last_call_closed.json")
    cfg["snapshot_due_helper_enabled"] = False
    cfg.update(overrides)
    Path(cfg["log_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["run_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["pc_drop_dir"]).mkdir(parents=True, exist_ok=True)
    return cfg


def write_cfg(root: Path, cfg: dict) -> Path:
    path = root / "config.json"
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return path


def write_due(root: Path, call8: str, *, due=True, **extra) -> Path:
    d = Path(root) / call8
    d.mkdir(parents=True, exist_ok=True)
    path = d / "pc_snapshot_due.json"
    doc = {"call_id": call8, "due": due, "written_at": "2026-11-24T13:25:24-07:00", "interval_seconds": 180}
    doc.update(extra)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return path


def run_helper(cfg_path: Path, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(HELPER), "--config", str(cfg_path), *argv],
        capture_output=True,
        text=True,
    )


class SnapshotDueHelperTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def _cfg(self, enabled: bool, current: str | None = "aa0aa0aa") -> Path:
        cfg = temp_cfg(self.root, snapshot_due_helper_enabled=enabled)
        if current:
            Path(cfg["run_dir"]).mkdir(parents=True, exist_ok=True)
            Path(cfg["run_dir"], "current_call").write_text(current + "\n", encoding="utf-8")
        return write_cfg(self.root, cfg)

    def test_check_off_with_due_flag_does_not_ask_parent_to_act(self):
        cfg = self._cfg(False, "aa0aa0aa")
        write_due(self.root, "aa0aa0aa", due=True)
        cp = run_helper(cfg, "check", "--call", "aa0aa0aa")
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("helper=off", cp.stdout)
        self.assertIn("due=true", cp.stdout)
        self.assertIn("act=no", cp.stdout)
        self.assertNotIn("parent_steps:", cp.stdout)
        self.assertIn("toggle is off", cp.stdout)

    def test_check_on_with_due_flag_asks_parent_and_exits_2(self):
        cfg = self._cfg(True, "aa0aa0aa")
        write_due(self.root, "aa0aa0aa", due=True)
        cp = run_helper(cfg, "check", "--call", "aa0aa0aa")
        self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)
        self.assertIn("helper=on", cp.stdout)
        self.assertIn("due=true", cp.stdout)
        self.assertIn("act=yes", cp.stdout)
        self.assertIn("parent_steps:", cp.stdout)
        self.assertIn("ListMachines", cp.stdout)
        self.assertIn("snapshot_due_helper.py ingest aa0aa0aa", cp.stdout)
        self.assertNotIn("IrisCall", cp.stdout.split("parent_steps:")[0])  # steps mention IrisCall as a prohibition
        self.assertIn("Do not touch IrisCall", cp.stdout)

    def test_check_on_without_due_flag_exits_0(self):
        cfg = self._cfg(True, "aa0aa0aa")
        cp = run_helper(cfg, "check", "--call", "aa0aa0aa")
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("due=false", cp.stdout)
        self.assertIn("act=no", cp.stdout)
        self.assertNotIn("parent_steps:", cp.stdout)

    def test_check_uses_current_call_when_no_argument(self):
        cfg = self._cfg(True, "aa0aa0aa")
        write_due(self.root, "aa0aa0aa", due=True)
        cp = run_helper(cfg, "check")
        self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)
        self.assertIn("call=aa0aa0aa", cp.stdout)

    def test_check_with_no_call_is_not_due(self):
        cfg = self._cfg(True, current=None)
        cp = run_helper(cfg, "check")
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("call=none", cp.stdout)
        self.assertIn("due=false", cp.stdout)

    def test_ingest_off_is_refused_and_does_not_ack(self):
        cfg = self._cfg(False, "aa0aa0aa")
        flag = write_due(self.root, "aa0aa0aa", due=True)
        before = flag.read_text()
        z = self.root / "stage.zip"
        z.write_bytes(b"PK\x03\x04 fake zip for test")
        cp = run_helper(cfg, "ingest", "aa0aa0aa", str(z))
        self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
        self.assertIn("helper=off", cp.stdout)
        self.assertIn("ack=no", cp.stdout)
        self.assertEqual(flag.read_text(), before)
        snaps = list((self.root / "aa0aa0aa" / "pc-snapshots").glob("*")) if (self.root / "aa0aa0aa" / "pc-snapshots").exists() else []
        self.assertEqual(snaps, [])

    def test_ingest_on_acknowledges_only_after_accept(self):
        cfg = self._cfg(True, "aa0aa0aa")
        flag = write_due(self.root, "aa0aa0aa", due=True)
        z = self.root / "stage.zip"
        z.write_bytes(b"PK\x03\x04 fake zip for test")
        cp = run_helper(cfg, "ingest", "aa0aa0aa", str(z))
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("ack=yes", cp.stdout)
        doc = json.loads(flag.read_text())
        self.assertIs(doc["due"], False)
        self.assertTrue(doc.get("acknowledged_at"))
        self.assertEqual(doc.get("acknowledged_by"), "snapshot_due_helper")
        snaps = list((self.root / "aa0aa0aa" / "pc-snapshots").iterdir())
        self.assertTrue(snaps)

    def test_ingest_on_missing_zip_does_not_ack(self):
        cfg = self._cfg(True, "aa0aa0aa")
        flag = write_due(self.root, "aa0aa0aa", due=True)
        before = json.loads(flag.read_text())
        cp = run_helper(cfg, "ingest", "aa0aa0aa", str(self.root / "missing.zip"))
        self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
        self.assertIn("ack=no", cp.stdout)
        after = json.loads(flag.read_text())
        self.assertIs(after["due"], True)
        self.assertEqual(after, before)

    def test_default_config_ships_helper_off(self):
        self.assertFalse(icb.default_config().get("snapshot_due_helper_enabled"))
        live = json.loads((JOB / "config.json").read_text())
        self.assertIs(live.get("snapshot_due_helper_enabled"), False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
