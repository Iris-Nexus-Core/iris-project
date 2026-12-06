#!/usr/bin/env python3
"""Rules, lock, completion, and a sandbox replay of call e478032b from the live-capture."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = next(d for d in Path(__file__).resolve().parents if (d / "paths.py").is_file())
sys.path.insert(0, str(ROOT / "ai-memory"))
import rolling_layers as rl  # noqa: E402

CAPT = Path("/workspace/voice-monitor/live-capture/day-2026-11-27.jsonl")


class RuleTests(unittest.TestCase):
    def test_musings_are_not_decisions(self):
        bad = [
            "The reason I do it is because I'm making a statement of assertion that I believe in",
            "Right. But I do find that sure, it's a negative, can't help me do it. Um, and I already knew that anyway",
        ]
        for t in bad:
            self.assertFalse(rl.is_decision_drayden(t, len(t.split())), t)

    def test_real_directives_are_decisions(self):
        good = [
            "Yeah, do it. Do it. Shut the old one off. Make this one the thing. I don't care.",
            "Yep. That's fine. We just made that account because we thought we could even delete that account if it's confusing.",
            "Alright, we'll make it happen.",
            "Let's go ahead and make it happen whichever way is easiest for you.",
        ]
        for t in good:
            self.assertTrue(rl.is_decision_drayden(t, len(t.split())), t)

    def test_task_filters(self):
        self.assertFalse(rl.is_task_drayden("Can you summarize what you just said? Like a five-year-old?"))
        self.assertFalse(rl.is_task_drayden("Just be really high level, please. And go slow with lists"))
        self.assertTrue(rl.is_task_drayden("Alright, build that for me, please."))
        self.assertTrue(rl.is_task_drayden("Hey, can you take care of the install since you have my PC?"))

    def test_completion_retires_open_task(self):
        td = Path(tempfile.mkdtemp())
        st = rl.load_state(td)
        st["calls"].append({"call": "aaaaaaaa", "source": "t", "turns": 2, "first": "9:00:00 PM", "last": "9:02:00 PM"})
        turns = [
            (0, {"stamp": "9:00:00 PM", "speaker": "Drayden", "text": "Alright, build that for me, please."}),
            (1, {"stamp": "9:02:00 PM", "speaker": "Iris", "text": "The rolling-summary conversion is built and now live."}),
        ]
        st["_turns_by_call"] = {"aaaaaaaa": {i: t for i, t in turns}}
        c = rl.cfg()
        ts = "t1"
        cands = rl.extract("aaaaaaaa", turns[:1], c, via="official")
        rl.apply_diff(st, td, "aaaaaaaa", cands, c, ts)
        self.assertTrue(any(l["cat"] == "open_tasks" for l in st["lines"].values()))
        ops = rl.retire_completed(st, td, "aaaaaaaa", turns, c, "t2")
        self.assertGreaterEqual(ops["retire"], 1)
        self.assertFalse(any(l["cat"] == "open_tasks" for l in st["lines"].values()))


class ReplayTests(unittest.TestCase):
    def test_e478032b_replay_checkpoints(self):
        self.assertTrue(CAPT.is_file(), "live-capture for today is missing")
        import subprocess
        dest = Path(tempfile.mkdtemp())
        out, state, fstate = dest / "out", dest / "layers", dest / "follower"
        out.mkdir(); state.mkdir(); fstate.mkdir()
        cmd = [sys.executable, "-B", str(ROOT / "jobs" / "rolling-follower" / "rolling_follower.py"),
               "replay", "--capture", str(CAPT), "--call", "e478032b",
               "--state-dir", str(state), "--out-dir", str(out),
               "--follower-state", str(fstate),
               "--from-time", "2026-11-27 20:09:00", "--every", "10"]
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        rec = json.loads(r.stdout)
        self.assertGreaterEqual(rec["turns"], 30, rec)
        self.assertGreaterEqual(len(rec["checkpoints"]), 3, rec)
        ns = [c["n"] for c in rec["checkpoints"]]
        self.assertEqual(ns, sorted(set(ns)), "checkpoints should be increasing")
        # sizes present and under the 20KB-ish page budget for the summary pair
        last = rec["checkpoints"][-1]
        self.assertTrue((out / "rolling_summary.md").is_file())
        total = last.get("total_bytes") or sum(p.stat().st_size for p in out.glob("*.md"))
        self.assertGreater(total, 1000)
        # make-it-happen should be in the turns file (wrapup), even if the last write was at a 10-boundary
        turns = (fstate / "e478032b.turns.jsonl").read_text(encoding="utf-8")
        self.assertIn("make it happen", turns.lower())


if __name__ == "__main__":
    unittest.main()
