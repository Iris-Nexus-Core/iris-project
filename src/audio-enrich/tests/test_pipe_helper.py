#!/usr/bin/env python3
"""Tests for the PC pipe helper's sender supervisor. No network, no live sender, no PC access."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path[:0] = [str(JOB), str(JOB / "pc")]

import pipe_helper as h  # noqa: E402


class TestSenderSupervisor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.starts = []

        def start_fn():
            self.starts.append(True)
            return {"started": True, "already_running": False, "pids": [99]}

        self.start_fn = start_fn

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, pids=(), ok=True, state=None, now=1000.0, **kw):
        return h.maybe_restart_sender(
            state=state if state is not None else {},
            now=now,
            start_fn=self.start_fn,
            pids_query=lambda: (list(pids), ok),
            here=self.root,
            **kw,
        )

    def test_restarts_when_sender_died_and_no_stop_or_guest(self):
        r = self._run(pids=())
        self.assertIn("auto_restart", r)
        self.assertEqual(len(self.starts), 1)

    def test_does_not_restart_when_sender_is_running(self):
        r = self._run(pids=(1612, 16016))
        self.assertEqual(r["skipped"], "already_running")
        self.assertEqual(self.starts, [])

    def test_does_not_restart_when_STOP_is_set(self):
        (self.root / "STOP").write_text("1")
        r = self._run(pids=())
        self.assertEqual(r["skipped"], "stop_or_guest")
        self.assertEqual(self.starts, [])

    def test_does_not_restart_when_guest_pause_is_on(self):
        (self.root / "GUEST_HERE").write_text("1")
        r = self._run(pids=())
        self.assertEqual(r["skipped"], "stop_or_guest")
        self.assertEqual(self.starts, [])

    def test_does_not_restart_when_HELPER_STOP_is_set(self):
        (self.root / "HELPER_STOP").write_text("1")
        r = self._run(pids=())
        self.assertEqual(r["skipped"], "stop_or_guest")
        self.assertEqual(self.starts, [])

    def test_does_not_restart_when_pid_query_failed(self):
        r = self._run(pids=(), ok=False)
        self.assertEqual(r["skipped"], "pid_query_failed")
        self.assertEqual(self.starts, [])

    def test_throttles_repeated_restarts(self):
        state = {}
        r1 = self._run(pids=(), state=state, now=1000.0)
        self.assertIn("auto_restart", r1)
        r2 = self._run(pids=(), state=state, now=1000.0 + 5)
        self.assertEqual(r2["skipped"], "retry_wait")
        r3 = self._run(pids=(), state=state, now=1000.0 + 15)
        self.assertIn("auto_restart", r3)
        self.assertEqual(len(self.starts), 2)

    def test_start_sender_on_linux_does_not_launch(self):
        # Safety: the box copy must never spawn the live PC sender.
        r = h.start_sender()
        self.assertEqual(r.get("error"), "not_windows")


if __name__ == "__main__":
    unittest.main()
