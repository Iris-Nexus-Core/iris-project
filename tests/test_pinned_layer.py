"""Tests for pinned_layer.py (build item 3). Temp files only; never the real
layer, ledger, sidecars, core files, HOT_START or where_we_are.md."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
# 2026-11-18: these tests cover the scaffold-ON code path. The master switch config/anti_interruption_scaffold.json has been OFF
# since 9:26 AM MST (Drayden, call 2de6b802), which made every scaffold test fail. Pin ON for this process and its subprocesses
# only (env override; the live config file is not touched). The OFF path is covered by jobs/anti-interruption-toggle/tests/test_scaffold_toggle.py.
os.environ["ANTI_INTERRUPTION_SCAFFOLD_ENABLED"] = "1"
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BASE = ROOT / "jobs" / "base-agent"
SCRIPT = BASE / "pinned_layer.py"
TZ = ZoneInfo("America/Phoenix")

WATCHED = [
    ROOT / "ai-memory" / "Iris_Core_Identity_v1.md",
    ROOT / "ai-memory" / "HOLISM_PRINCIPLE.md",
    ROOT / "ai-memory" / "IDENTITY_CORE.md",
    ROOT / "ai-memory" / "BELIEF_LAYER.md",
    ROOT / "ai-memory" / "BEHAVIORAL_LAYER.md",
    ROOT / "ai-memory" / "Values_Learned_from_Drayden.md",
    ROOT / "deliverables" / "Iris_Core_Identity_v1.md",
    ROOT / "ai-memory" / "hot" / "HOT_START.txt",
    ROOT / "ai-memory" / "hot" / "where_we_are.md",
    ROOT / "ai-memory" / "interruption_pass_ledger.jsonl",
    ROOT / "ai-memory" / "hot" / "pinned_interruption_layer.json",
    ROOT / "ai-memory" / "pinned_interruption_archive.jsonl",
]


def snap():
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in WATCHED if p.exists()}


T0 = datetime(2026, 11, 16, 18, 0, 0, tzinfo=TZ)


def write_turns(path: Path, n: int = 30, long_text_at: int | None = None) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for i in range(1, n + 1):
            t = T0 + timedelta(seconds=10 * i)
            text = f"turn {i} text"
            if long_text_at == i:
                text = "long " * 400
            f.write(json.dumps({"index": i, "speaker": "You" if i % 2 else "Bot",
                                "start": t.isoformat(),
                                "start_log": t.strftime("%Y-%m-%d %-I:%M:%S %p MST"),
                                "text": text}) + "\n")


class PinnedLayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = snap()

    @classmethod
    def tearDownClass(cls):
        assert snap() == cls.before, "a real file changed during the pinned-layer tests"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.turns = self.tmp / "call-x.turns.jsonl"
        write_turns(self.turns)
        self.env = dict(os.environ,
                        PINNED_LAYER_JSON=str(self.tmp / "hot" / "layer.json"),
                        PINNED_LAYER_MD=str(self.tmp / "hot" / "layer.md"),
                        PINNED_LAYER_ARCHIVE=str(self.tmp / "archive.jsonl"),
                        PINNED_LAYER_LEDGER=str(self.tmp / "ledger.jsonl"))

    def run_cli(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=self.env)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def layer(self):
        return json.loads((self.tmp / "hot" / "layer.json").read_text())

    def test_pin_by_index_five_before_five_after(self):
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "12",
                     "--open-thread", "open question five", "--return-cue", "Back to item five.")
        L = self.layer()
        self.assertEqual([t["index"] for t in L["before"]], [8, 9, 10, 11, 12])
        self.assertEqual([t["index"] for t in L["after"]], [13, 14, 15, 16, 17])
        self.assertEqual(L["open_thread"], "open question five")
        self.assertEqual(L["return_cue"], "Back to item five.")
        self.assertFalse(L["open_thread_derived"])
        md = (self.tmp / "hot" / "layer.md").read_text()
        self.assertIn("Return cue:** Back to item five.", md)
        self.assertIn("6.1.9", md)

    def test_edges_near_start_and_end(self):
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "2")
        self.assertEqual([t["index"] for t in self.layer()["before"]], [1, 2])
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "28")
        self.assertEqual([t["index"] for t in self.layer()["after"]], [29, 30])

    def test_pin_by_time_uses_last_turn_started_before(self):
        when = (T0 + timedelta(seconds=10 * 7 + 4)).isoformat()
        self.run_cli("pin", "--turns", str(self.turns), "--at-time", when)
        self.assertEqual(self.layer()["point"]["index"], 7)
        self.run_cli("pin", "--turns", str(self.turns), "--at-time", "2026-11-16 6:01:35 PM MST")
        self.assertEqual(self.layer()["point"]["index"], 9)

    def test_pin_from_ledger_is_read_only(self):
        ledger = self.tmp / "ledger.jsonl"
        ledger.write_text(json.dumps({"id": "IP-1", "start_turn": 20, "return_turn": 26,
                                      "call_id": "abc", "type": "side_topic"}) + "\n")
        before = ledger.read_bytes()
        self.run_cli("pin", "--turns", str(self.turns), "--from-ledger", "IP-1")
        L = self.layer()
        self.assertEqual(L["point"]["index"], 20)
        self.assertEqual(L["call_id"], "abc")
        self.assertEqual(L["interruption_type"], "side_topic")
        self.assertEqual(L["ledger_return_turn"], 26)
        self.assertEqual(ledger.read_bytes(), before)

    def test_holds_signals_skip_waiting_on_bot(self):
        holds = self.tmp / "call-x.holds.jsonl"
        evs = [
            {"event": "hold_start", "kind": "remote_silence", "awaiting": "caller", "t": (T0 + timedelta(seconds=55)).isoformat(), "seq": 2},
            {"event": "hold_start", "kind": "caller_silence", "awaiting": "caller", "t": (T0 + timedelta(seconds=85)).isoformat(), "seq": 3},
            {"event": "mutual_silence_start", "awaiting": "bot", "t": (T0 + timedelta(seconds=205)).isoformat(), "seq": 4},
            {"event": "hold_start", "kind": "caller_silence", "awaiting": "bot", "t": (T0 + timedelta(seconds=205)).isoformat(), "seq": 5},
        ]
        holds.write_text("".join(json.dumps(e) + "\n" for e in evs))
        before = holds.read_bytes()
        r = self.run_cli("candidates", "--holds", str(holds), "--turns", str(self.turns))
        self.assertIn("seq 3", r.stdout)
        self.assertNotIn("seq 2", r.stdout)
        self.assertNotIn("seq 4", r.stdout)
        self.assertNotIn("seq 5", r.stdout)
        self.run_cli("pin", "--turns", str(self.turns), "--from-holds", str(holds))
        self.assertEqual(self.layer()["point"]["index"], 8)
        self.assertEqual(holds.read_bytes(), before)

    def test_size_cap_trims_turns_with_pointer(self):
        write_turns(self.turns, long_text_at=10)
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "12", "--max-bytes", "4096")
        L = self.layer()
        self.assertLessEqual(L["bytes"], 4096)
        self.assertLessEqual((self.tmp / "hot" / "layer.md").stat().st_size, 4096)
        long_turn = [t for t in L["before"] if t["index"] == 10][0]
        self.assertTrue(long_turn["trimmed"])
        self.assertIn("#index=10", long_turn["full_text_at"])

    def test_cap_too_small_refuses_and_writes_nothing(self):
        r = self.run_cli("pin", "--turns", str(self.turns), "--at-index", "12", "--max-bytes", "200", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / "hot" / "layer.json").exists())

    def test_derived_thread_is_marked_unconfirmed(self):
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "12")
        L = self.layer()
        self.assertTrue(L["open_thread_derived"])
        self.assertEqual(L["open_thread"], "turn 11 text")  # last caller turn before the point
        self.assertIn("not confirmed", (self.tmp / "hot" / "layer.md").read_text())

    def test_clear_archives_and_never_deletes(self):
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "12", "--return-cue", "cue")
        r = self.run_cli("clear", "--reason", "back on item five", "--drayden-yes", "yes, that's it")
        self.assertIn("CLEARED", r.stdout)
        L = self.layer()
        self.assertEqual(L["status"], "cleared")
        self.assertEqual(L["was"]["point"]["index"], 12)
        rows = [json.loads(x) for x in (self.tmp / "archive.jsonl").read_text().splitlines()]
        self.assertEqual([r["status"] for r in rows], ["pinned", "cleared"])
        self.assertEqual(rows[-1]["drayden_yes"], "yes, that's it")
        self.assertIn("No active pinned layer", (self.tmp / "hot" / "layer.md").read_text())
        self.assertIn("nothing to clear", self.run_cli("clear", "--reason", "again").stdout)

    def test_repin_supersedes_previous_in_archive(self):
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "10")
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "20")
        rows = [json.loads(x) for x in (self.tmp / "archive.jsonl").read_text().splitlines()]
        self.assertEqual([r["status"] for r in rows], ["pinned", "superseded", "pinned"])
        self.assertEqual(rows[1]["layer"]["point"]["index"], 10)

    def test_exactly_one_point_source_required(self):
        r = self.run_cli("pin", "--turns", str(self.turns), ok=False)
        self.assertEqual(r.returncode, 2)
        r = self.run_cli("pin", "--turns", str(self.turns), "--at-index", "3", "--at-time", "2026-11-16 6:00:30 PM MST", ok=False)
        self.assertEqual(r.returncode, 2)

    def test_status_reports_cross_session_not_built(self):
        self.run_cli("pin", "--turns", str(self.turns), "--at-index", "12")
        self.assertIn("wish list item 1", self.layer()["cross_session"])
        self.assertIn("ACTIVE", self.run_cli("status").stdout)


class PerceptiveWindowPinnedTests(unittest.TestCase):
    """The pinned layer extends the perceptive-window invariant: it adds at the
    front and never strips or alters an own prior reply."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(BASE))
        from base_agent import perception  # noqa
        from base_agent.errors import ProtectedInvariantError  # noqa
        cls.p = perception
        cls.err = ProtectedInvariantError

    def window(self):
        w = self.p.PerceptiveWindow()
        w.add("t1", "user", "first")
        w.add("t1-r", "agent", "A long own reply, kept in full. " * 30)
        w.add("t2", "user", "second")
        w.add("t2-r", "agent", "Short reply.")
        return w

    def test_every_variant_with_pinned_keeps_replies_and_puts_layer_first(self):
        w = self.window()
        cur = {"speaker": "user", "text": "now", "clip_ref": None}
        for name in self.p.VARIANTS:
            with self.subTest(variant=name):
                ctx = self.p.build_context_with_pinned(name, w, "", "", cur, "PINNED: back to item five")
                self.assertTrue(ctx.startswith(self.p.PINNED_HEADER))
                for reply in w.own_replies:
                    self.assertIn(reply, ctx)
                self.assertTrue(ctx.endswith(self.p.build_context(name, w, "", "", cur)))

    def test_no_pinned_layer_is_identical_to_base(self):
        w = self.window()
        cur = {"speaker": "user", "text": "now"}
        self.assertEqual(self.p.build_context_with_pinned("base", w, "", "", cur, None),
                         self.p.build_context("base", w, "", "", cur))

    def test_oversized_pinned_layer_refused(self):
        with self.assertRaises(ValueError):
            self.p.build_context_with_pinned("base", self.window(), "", "", {"speaker": "user", "text": "x"},
                                             "x" * (self.p.PINNED_MAX_BYTES + 1))

    def test_stripping_variant_still_caught_with_pinned(self):
        self.p.VARIANTS["bad_strip"] = lambda w, s, r, c: "summary only"
        try:
            with self.assertRaises(self.err):
                self.p.build_context_with_pinned("bad_strip", self.window(), "", "", {"speaker": "user", "text": "x"}, "PIN")
        finally:
            del self.p.VARIANTS["bad_strip"]


if __name__ == "__main__":
    unittest.main(verbosity=2)
