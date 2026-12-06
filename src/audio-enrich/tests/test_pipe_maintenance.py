#!/usr/bin/env python3
"""Tests for the unified audio-pipe maintenance config. Read-only on live files; temp copies for mutations.
Does not touch the live receiver, recognizer or watchdog."""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path[:0] = [str(JOB), str(JOB / "pc")]

import pipe_maintenance as m  # noqa: E402
import pipe_watchdog as w  # noqa: E402

LIVE_CFG = Path("/workspace/iris/config/audio_pipe_maintenance.json")


def live():
    return json.loads(LIVE_CFG.read_text(encoding="utf-8"))


class TestMaintenanceConfig(unittest.TestCase):
    def test_live_config_audit_is_clean(self):
        self.assertEqual(m.audit(live(), root=JOB), [])

    def test_required_timing_values(self):
        t = live()["timing"]
        self.assertEqual(t["reconnect_reset_seconds"], 2.0)
        self.assertEqual((t["keepalive_ping_interval_seconds"], t["keepalive_ping_timeout_seconds"]), (20, 60))
        self.assertEqual(t["pc_start_seconds"], 30.0)
        self.assertEqual(t["red_seconds"], 60.0)

    def test_every_action_has_one_known_owner(self):
        cfg = live()
        ids = {c["id"] for c in cfg["components"]}
        self.assertEqual(len(ids), len(cfg["components"]), "duplicate component id")
        for name, act in cfg["recovery_actions"].items():
            self.assertIsInstance(act["owner"], str, name)
            self.assertTrue(act["owner"] in ids or act["owner"].startswith("manual"), name)

    def test_owner_removed_is_flagged(self):
        cfg = live()
        del cfg["recovery_actions"]["request_pc_sender_start"]["owner"]
        self.assertTrue(any("no single owner" in p for p in m.audit(cfg, root=JOB)))

    def test_unknown_owner_is_flagged(self):
        cfg = live()
        cfg["recovery_actions"]["reconnect_box_to_pc_link"]["owner"] = "second_watchdog"
        self.assertTrue(any("not a component" in p for p in m.audit(cfg, root=JOB)))

    def test_every_diagnostic_is_temporary_with_sunset(self):
        cfg = live()
        taps = {k: v for k, v in cfg["diagnostics"].items() if isinstance(v, dict)}
        self.assertGreaterEqual(len(taps), 4)
        for k, v in taps.items():
            self.assertEqual(v["label"], "TEMPORARY", k)
            self.assertIsInstance(v["enabled"], bool, k)
            self.assertEqual(v["sunset_note"], "remove after migration off the PC pipe", k)

    def test_unlabeled_diagnostic_is_flagged(self):
        cfg = live()
        cfg["diagnostics"]["voice_monitor_logging"]["label"] = "permanent"
        self.assertTrue(any("not labeled TEMPORARY" in p for p in m.audit(cfg, root=JOB)))

    def test_code_mismatch_is_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "pc").mkdir()
            (root / "audio_receiver.py").write_text(
                "ping_interval=20, ping_timeout=20\nback = 2.0\nback = min(60.0, back * 2)\n")
            (root / "pc" / "doors.py").write_text("ping_interval=20, ping_timeout=60\n")
            problems = m.audit(live(), root=root)
            self.assertTrue(any("audio_receiver.py keepalive" in p for p in problems), problems)
            self.assertFalse(any("doors.py" in p for p in problems), problems)

    def test_start_must_precede_red(self):
        cfg = live()
        cfg["timing"]["pc_start_seconds"] = 90.0
        self.assertTrue(any("less than red_seconds" in p for p in m.audit(cfg, root=JOB)))

    def test_overlay_ignores_bad_values(self):
        self.assertEqual(m.timing_overlay({"timing": {"pc_start_seconds": "x", "red_seconds": -1}}), {})
        self.assertEqual(m.timing_overlay({"timing": {"pc_start_seconds": 30, "red_seconds": 60}}),
                         {"restart_after_seconds": 30.0, "grace_seconds": 60.0})
        self.assertEqual(m.timing_overlay(None), {})


class TestWatchdogReadsMaintenance(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("IRIS_PIPE_MAINT_CONFIG", "IRIS_PIPE_WATCH_CONFIG")}

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_watchdog_takes_timing_from_maintenance_config(self):
        with tempfile.TemporaryDirectory() as d:
            alert = Path(d) / "alert.json"
            alert.write_text(json.dumps({"enabled": True}))
            maint = Path(d) / "maint.json"
            cfg = live()
            cfg["timing"]["pc_start_seconds"] = 11.0
            cfg["timing"]["red_seconds"] = 22.0
            maint.write_text(json.dumps(cfg))
            os.environ["IRIS_PIPE_MAINT_CONFIG"] = str(maint)
            c = w.load_config(alert)
            self.assertEqual((c["restart_after_seconds"], c["grace_seconds"]), (11.0, 22.0))
            self.assertTrue(c.get("_maintenance_loaded"))

    def test_missing_maintenance_config_falls_back_to_30_60(self):
        with tempfile.TemporaryDirectory() as d:
            alert = Path(d) / "alert.json"
            alert.write_text(json.dumps({"enabled": True}))
            os.environ["IRIS_PIPE_MAINT_CONFIG"] = str(Path(d) / "nope.json")
            c = w.load_config(alert)
            self.assertEqual((c["restart_after_seconds"], c["grace_seconds"]), (30.0, 60.0))
            self.assertFalse(c.get("_maintenance_loaded"))

    def test_unreadable_maintenance_config_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            alert = Path(d) / "alert.json"
            alert.write_text(json.dumps({"enabled": True}))
            bad = Path(d) / "bad.json"
            bad.write_text("{not json")
            os.environ["IRIS_PIPE_MAINT_CONFIG"] = str(bad)
            c = w.load_config(alert)
            self.assertEqual((c["restart_after_seconds"], c["grace_seconds"]), (30.0, 60.0))

    def test_live_alert_config_has_no_duplicate_timing_keys(self):
        d = json.loads(Path("/workspace/iris/config/audio_pipe_alert.json").read_text())
        for k in ("restart_after_seconds", "grace_seconds", "control_min_interval_seconds"):
            self.assertNotIn(k, d, f"{k} would duplicate the maintenance config")
        self.assertEqual(d["maintenance_config"], str(LIVE_CFG))

    def test_live_load_config_matches_maintenance_file(self):
        os.environ.pop("IRIS_PIPE_MAINT_CONFIG", None)
        os.environ.pop("IRIS_PIPE_WATCH_CONFIG", None)
        c = w.load_config()
        t = live()["timing"]
        self.assertEqual(c["restart_after_seconds"], t["pc_start_seconds"])
        self.assertEqual(c["grace_seconds"], t["red_seconds"])
        self.assertEqual(c["control_min_interval_seconds"], t["start_resend_min_interval_seconds"])

    def test_watchdog_never_restarts_or_kills_processes(self):
        src = (JOB / "pipe_watchdog.py").read_text(encoding="utf-8")
        for bad in ("subprocess", "Popen", "os.system", "pkill", "killall", "signal.SIG", "SIGTERM", "SIGKILL"):
            self.assertNotIn(bad, src, f"watchdog must stay detect-and-report only: found {bad}")


if __name__ == "__main__":
    unittest.main()
