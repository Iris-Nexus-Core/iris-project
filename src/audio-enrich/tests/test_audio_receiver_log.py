#!/usr/bin/env python3
"""Tests for the throttled 'no sealed URL' receiver log. Does not start or touch the live receiver."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path[:0] = [str(JOB), str(JOB / "pc")]

import audio_receiver as ar  # noqa: E402


class TestNoUrlLog(unittest.TestCase):
    def setUp(self):
        ar._NO_URL_LOG["t"] = 0.0
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "receiver.log"

    def tearDown(self):
        self.tmp.cleanup()
        ar._NO_URL_LOG["t"] = 0.0

    def test_writes_once_per_minute(self):
        t0 = 1_000_000.0
        self.assertTrue(ar._log_no_url(now=t0, path=self.path, min_interval=60))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("no sealed URL (PC sender not publishing)", text)
        self.assertFalse(ar._log_no_url(now=t0 + 59, path=self.path, min_interval=60))
        self.assertEqual(self.path.read_text(encoding="utf-8"), text)
        self.assertTrue(ar._log_no_url(now=t0 + 60, path=self.path, min_interval=60))
        self.assertEqual(self.path.read_text(encoding="utf-8").count("no sealed URL"), 2)


if __name__ == "__main__":
    unittest.main()
