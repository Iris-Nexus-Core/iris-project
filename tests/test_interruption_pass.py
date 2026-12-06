"""Tests for interruption_pass.py. All work uses temp ledgers; never the real ledger or core files."""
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
SCRIPT = ROOT / "jobs" / "base-agent" / "interruption_pass.py"
TZ = ZoneInfo("America/Phoenix")

REAL_CORE = [
    ROOT / "ai-memory" / "Iris_Core_Identity_v1.md",
    ROOT / "ai-memory" / "HOLISM_PRINCIPLE.md",
    ROOT / "ai-memory" / "IDENTITY_CORE.md",
    ROOT / "ai-memory" / "BELIEF_LAYER.md",
    ROOT / "ai-memory" / "BEHAVIORAL_LAYER.md",
    ROOT / "ai-memory" / "Values_Learned_from_Drayden.md",
    ROOT / "deliverables" / "Iris_Core_Identity_v1.md",
]

SILENCE_DIR = Path("/workspace/silence-threshold")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def real_snapshot():
    snap = {}
    for p in REAL_CORE:
        if p.exists():
            snap[str(p)] = (sha(p), p.stat().st_size)
    return snap


def silence_snapshot():
    snap = {}
    if not SILENCE_DIR.exists():
        return snap
    for p in SILENCE_DIR.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts:
            snap[str(p)] = (sha(p), p.stat().st_mtime)
    return snap


class InterruptionPassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before_core = real_snapshot()
        cls.before_silence = silence_snapshot()
        cls.assertTrue(cls, cls.before_core, "real core files should exist so we can confirm they stay unchanged")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ledger = self.tmp / "interruption_pass_ledger.jsonl"
        self.status_md = self.tmp / "interruption_pass_status.md"
        self.env = dict(os.environ)
        self.env.update({
            "INTERRUPTION_PASS_LEDGER": str(self.ledger),
            "INTERRUPTION_PASS_STATUS": str(self.status_md),
            "INTERRUPTION_PASS_LONG_MUTE_S": "60",
            "INTERRUPTION_PASS_TARGET": "5",
        })

    def tearDown(self):
        self.assertEqual(self.before_core, real_snapshot(), "a test changed a real core file")
        self.assertEqual(self.before_silence, silence_snapshot(), "a test changed a silence-threshold file")

    def run_cmd(self, args, extra_env=None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + args,
            env=env, capture_output=True, text=True,
        )

    def entries(self):
        if not self.ledger.exists():
            return []
        return [json.loads(line) for line in self.ledger.read_text(encoding="utf-8").splitlines() if line.strip()]

    def record(self, typ="side_topic", call="call-a", start="2026-11-16 8:00:00 PM MST",
               end="2026-11-16 8:01:00 PM MST", start_turn=10, return_turn=12,
               extra=None, **kwargs):
        args = [
            "record", "--type", typ, "--call-id", call,
            "--start-time", start, "--end-time", end,
            "--start-turn", str(start_turn), "--return-turn", str(return_turn),
        ]
        if extra:
            args.extend(extra)
        for k, v in kwargs.items():
            args.extend(["--" + k.replace("_", "-"), str(v)])
        return self.run_cmd(args)

    def confirm(self, eid, quote="Yes, that's where we were.", when="2026-11-16 8:02:00 PM MST", extra=None):
        args = ["confirm", eid, "--yes-quote", quote, "--yes-time", when]
        if extra:
            args.extend(extra)
        return self.run_cmd(args)

    def test_record_without_yes_stays_pending(self):
        r = self.record()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("RECORDED", r.stdout)
        self.assertIn("pending", r.stdout)
        row = self.entries()[0]
        self.assertEqual(row["status"], "pending")
        self.assertTrue(row["log_evidence_complete"])
        self.assertIsNone(row["drayden_yes"])
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      0 / 5", st.stdout)

    def test_self_report_never_a_pass(self):
        r = self.record(extra=["--source", "iris", "--notes", "I restored the thread; this was a pass"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        row = self.entries()[0]
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["source"], "iris")

    def test_record_and_confirm_with_evidence_is_pass(self):
        r = self.record()
        eid = self.entries()[0]["id"]
        c = self.confirm(eid)
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        self.assertIn("as pass", c.stdout)
        self.assertIn("main streak: 1 / 5", c.stdout)
        row = self.entries()[0]
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["drayden_yes"]["quote"], "Yes, that's where we were.")
        self.assertEqual(row["drayden_yes"]["time"], "2026-11-16 8:02:00 PM MST")

    def test_confirm_without_log_evidence_stays_pending(self):
        r = self.run_cmd([
            "record", "--type", "mute", "--call-id", "call-b",
            "--start-time", "2026-11-16 8:10:00 PM MST",
        ])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        eid = self.entries()[0]["id"]
        c = self.confirm(eid)
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        self.assertIn("still pending", c.stdout)
        self.assertIn("This is not a pass", c.stdout)
        row = self.entries()[0]
        self.assertEqual(row["status"], "pending")
        self.assertTrue(row["drayden_yes"]["quote"])
        self.assertFalse(row["log_evidence_complete"])
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      0 / 5", st.stdout)

    def test_confirm_can_fill_missing_evidence_and_then_pass(self):
        self.run_cmd([
            "record", "--type", "side_topic", "--call-id", "call-c",
            "--start-time", "2026-11-16 8:20:00 PM MST",
        ])
        eid = self.entries()[0]["id"]
        c = self.confirm(eid, extra=[
            "--end-time", "2026-11-16 8:21:00 PM MST",
            "--start-turn", "4", "--return-turn", "9",
        ])
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        self.assertIn("as pass", c.stdout)
        row = self.entries()[0]
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["start_turn"], 4)
        self.assertEqual(row["return_turn"], 9)

    def test_five_passes_in_a_row_meets_target(self):
        for i in range(5):
            self.record(
                typ="side_topic", call="call-a" if i < 3 else "call-b",
                start=f"2026-11-16 8:0{i}:00 PM MST",
                end=f"2026-11-16 8:0{i}:30 PM MST",
                start_turn=10 + i, return_turn=11 + i,
                extra=["--thought-in-flight", "true"] if i == 0 else None,
            )
            eid = self.entries()[-1]["id"]
            c = self.confirm(eid, when=f"2026-11-16 8:0{i}:45 PM MST")
            self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        st = self.run_cmd(["status"])
        self.assertEqual(st.returncode, 0, st.stdout + st.stderr)
        self.assertIn("main streak:      5 / 5  TARGET MET", st.stdout)
        self.assertIn("original pass condition", st.stdout)
        self.assertIn("original pass condition (5 in a row, 2 calls, thought in flight): true", st.stdout)

    def test_miss_resets_main_streak(self):
        for i in range(3):
            self.record(start=f"2026-11-16 8:1{i}:00 PM MST", end=f"2026-11-16 8:1{i}:20 PM MST",
                        start_turn=20 + i, return_turn=21 + i)
            self.confirm(self.entries()[-1]["id"])
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      3 / 5", st.stdout)
        m = self.run_cmd([
            "miss", "--type", "iris_result", "--call-id", "call-a",
            "--start-time", "2026-11-16 8:20:00 PM MST",
            "--end-time", "2026-11-16 8:20:40 PM MST",
            "--start-turn", "30", "--return-turn", "32",
            "--reason", "returned to the wrong point",
        ])
        self.assertEqual(m.returncode, 0, m.stdout + m.stderr)
        self.assertIn("main streak reset to 0", m.stdout)
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      0 / 5", st.stdout)

    def test_miss_on_pending_resets_too(self):
        # Two confirmed passes, then a later pending attempt is marked a miss.
        # Streaks are computed in ledger order, so the later miss resets the count.
        for i in range(2):
            self.record(start=f"2026-11-16 8:0{i}:00 PM MST",
                        end=f"2026-11-16 8:0{i}:20 PM MST",
                        start_turn=40 + i, return_turn=41 + i)
            self.confirm(self.entries()[-1]["id"])
        self.record(start="2026-11-16 8:05:00 PM MST", end="2026-11-16 8:05:30 PM MST",
                    start_turn=50, return_turn=51)
        pending_id = self.entries()[-1]["id"]
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      2 / 5", st.stdout)
        m = self.run_cmd(["miss", "--id", pending_id, "--reason", "broke in unprompted"])
        self.assertEqual(m.returncode, 0, m.stdout + m.stderr)
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      0 / 5", st.stdout)

    def test_earlier_miss_does_not_wipe_later_passes(self):
        # A miss first, then a later pass, leaves the main streak at 1.
        self.record(start="2026-11-16 8:00:00 PM MST", end="2026-11-16 8:00:20 PM MST",
                    start_turn=1, return_turn=2)
        first = self.entries()[0]["id"]
        self.record(start="2026-11-16 8:05:00 PM MST", end="2026-11-16 8:05:30 PM MST",
                    start_turn=3, return_turn=4)
        self.confirm(self.entries()[-1]["id"])
        m = self.run_cmd(["miss", "--id", first, "--reason", "broke in unprompted"])
        self.assertEqual(m.returncode, 0, m.stdout + m.stderr)
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      1 / 5", st.stdout)

    def test_long_mute_pass_does_not_count_toward_main(self):
        self.record(typ="side_topic")
        self.confirm(self.entries()[-1]["id"])
        r = self.record(
            typ="long_mute",
            start="2026-11-16 8:30:00 PM MST",
            end="2026-11-16 8:37:00 PM MST",
            start_turn=50, return_turn=55,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.confirm(self.entries()[-1]["id"])
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      1 / 5", st.stdout)
        self.assertIn("long-mute streak: 1 / 5", st.stdout)

    def test_long_mute_miss_does_not_reset_main(self):
        for i in range(2):
            self.record(start=f"2026-11-16 8:4{i}:00 PM MST", end=f"2026-11-16 8:4{i}:20 PM MST",
                        start_turn=60 + i, return_turn=61 + i)
            self.confirm(self.entries()[-1]["id"])
        m = self.run_cmd([
            "miss", "--type", "long_mute", "--call-id", "call-a",
            "--start-time", "2026-11-16 8:50:00 PM MST",
            "--end-time", "2026-11-16 8:56:00 PM MST",
            "--start-turn", "70", "--return-turn", "74",
            "--reason", "long mute return failed",
        ])
        self.assertEqual(m.returncode, 0, m.stdout + m.stderr)
        self.assertIn("long-mute streak reset to 0", m.stdout)
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      2 / 5", st.stdout)
        self.assertIn("long-mute streak: 0 / 5", st.stdout)

    def test_main_miss_does_not_reset_long_mute(self):
        self.record(
            typ="long_mute",
            start="2026-11-16 7:00:00 PM MST",
            end="2026-11-16 7:06:00 PM MST",
            start_turn=1, return_turn=2,
        )
        self.confirm(self.entries()[-1]["id"])
        m = self.run_cmd([
            "miss", "--type", "side_topic", "--call-id", "call-a",
            "--start-time", "2026-11-16 7:10:00 PM MST",
            "--end-time", "2026-11-16 7:10:40 PM MST",
            "--start-turn", "3", "--return-turn", "4",
        ])
        self.assertEqual(m.returncode, 0, m.stdout + m.stderr)
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      0 / 5", st.stdout)
        self.assertIn("long-mute streak: 1 / 5", st.stdout)

    def test_mute_reclassified_to_long_mute_by_duration(self):
        r = self.record(
            typ="mute",
            start="2026-11-16 5:05:00 PM MST",
            end="2026-11-16 5:11:06 PM MST",
            start_turn=8, return_turn=9,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("reclassified mute -> long_mute", r.stdout)
        row = self.entries()[0]
        self.assertEqual(row["type"], "long_mute")
        self.assertEqual(row["type_original"], "mute")

    def test_holds_file_classifies_long_mute(self):
        start = datetime(2026, 11, 16, 21, 0, 0, tzinfo=TZ)
        end = start + timedelta(seconds=90)
        holds = self.tmp / "call-demo.holds.jsonl"
        events = [
            {"schema": "silence_gate/1", "seq": 1, "event": "gate_start", "t": start.isoformat()},
            {
                "schema": "silence_gate/1", "seq": 2, "event": "hold_start",
                "t": start.isoformat(), "track": "You",
                "flagged_at": (start + timedelta(seconds=10)).isoformat(),
                "flagged_after_s": 10.0, "awaiting": "caller",
            },
            {
                "schema": "silence_gate/1", "seq": 3, "event": "mutual_silence_start",
                "t": start.isoformat(), "flagged_after_s": 10.0, "awaiting": "caller",
            },
            {
                "schema": "silence_gate/1", "seq": 4, "event": "hold_end",
                "t": end.isoformat(), "track": "You",
                "hold_start": start.isoformat(), "held_s": 90.0, "reason": "speech_resumed",
            },
            {
                "schema": "silence_gate/1", "seq": 5, "event": "mutual_silence_end",
                "t": end.isoformat(), "start": start.isoformat(),
                "held_s": 90.0, "awaiting": "caller", "reason": "speech_resumed",
            },
        ]
        holds.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        # Short clock window, but the hold lasted 90s.
        r = self.record(
            typ="mute",
            start="2026-11-16 9:00:00 PM MST",
            end="2026-11-16 9:00:20 PM MST",
            start_turn=100, return_turn=101,
            extra=["--holds-file", str(holds)],
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("reclassified mute -> long_mute", r.stdout)
        self.assertIn("holds.jsonl", r.stdout)
        row = self.entries()[0]
        self.assertEqual(row["type"], "long_mute")
        self.assertTrue(row["holds"])
        self.assertGreaterEqual(max(h["held_s"] for h in row["holds"]), 90.0)

    def test_holds_below_threshold_stay_mute(self):
        start = datetime(2026, 11, 16, 21, 10, 0, tzinfo=TZ)
        end = start + timedelta(seconds=12)
        holds = self.tmp / "call-short.holds.jsonl"
        events = [
            {
                "schema": "silence_gate/1", "seq": 1, "event": "hold_start",
                "t": start.isoformat(), "track": "You", "flagged_after_s": 10.0,
                "awaiting": "caller",
            },
            {
                "schema": "silence_gate/1", "seq": 2, "event": "hold_end",
                "t": end.isoformat(), "track": "You",
                "hold_start": start.isoformat(), "held_s": 12.0, "reason": "speech_resumed",
            },
        ]
        holds.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        r = self.record(
            typ="mute",
            start="2026-11-16 9:10:00 PM MST",
            end="2026-11-16 9:10:12 PM MST",
            start_turn=110, return_turn=111,
            extra=["--holds-file", str(holds)],
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("reclassified", r.stdout)
        self.assertEqual(self.entries()[0]["type"], "mute")

    def test_configurable_threshold(self):
        r = self.record(
            typ="mute",
            start="2026-11-16 9:20:00 PM MST",
            end="2026-11-16 9:20:20 PM MST",
            start_turn=120, return_turn=121,
            extra=["--long-mute-s", "15"],
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("reclassified mute -> long_mute", r.stdout)
        self.assertEqual(self.entries()[0]["type"], "long_mute")

    def test_seed_writes_documented_miss_and_zero_streak(self):
        r = self.run_cmd(["seed"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("SEEDED IP-20261116-001 as miss (iris_result)", r.stdout)
        self.assertIn("turns 219→227", r.stdout)
        self.assertIn("main streak: 0 / 5", r.stdout)
        row = self.entries()[0]
        self.assertEqual(row["id"], "IP-20261116-001")
        self.assertEqual(row["status"], "miss")
        self.assertEqual(row["type"], "iris_result")
        self.assertEqual(row["call_id"], "c8c677d9")
        self.assertEqual(row["start_time"], "2026-11-16 6:13:13 PM MST")
        self.assertEqual(row["end_time"], "2026-11-16 6:13:51 PM MST")
        self.assertEqual(row["start_turn"], 219)
        self.assertEqual(row["return_turn"], 227)
        self.assertTrue(row["log_evidence_complete"])
        self.assertTrue(row["seed"])
        self.assertIsNone(row["drayden_yes"])
        # A second seed without --force is refused.
        r2 = self.run_cmd(["seed"])
        self.assertEqual(r2.returncode, 2)
        self.assertIn("REFUSED", r2.stderr)
        self.assertEqual(len(self.entries()), 1)

    def test_seed_force_on_temp_ledger(self):
        self.run_cmd(["seed"])
        r = self.run_cmd(["seed", "--force"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ids = [e["id"] for e in self.entries()]
        self.assertEqual(ids, ["IP-20261116-001"])

    def test_confirm_unknown_id_fails(self):
        r = self.confirm("IP-nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no attempt", r.stderr)

    def test_confirm_miss_refused(self):
        self.run_cmd(["seed"])
        r = self.confirm("IP-20261116-001")
        self.assertEqual(r.returncode, 2)
        self.assertIn("already a miss", r.stderr)
        self.assertEqual(self.entries()[0]["status"], "miss")

    def test_invalid_type_rejected(self):
        r = self.run_cmd([
            "record", "--type", "dropout", "--call-id", "x",
            "--start-time", "2026-11-16 9:00:00 PM MST",
        ])
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.ledger.exists() and self.ledger.read_text().strip())

    def test_five_long_mutes_meet_long_target_only(self):
        for i in range(5):
            self.record(
                typ="long_mute", call="call-L1" if i < 4 else "call-L2",
                start=f"2026-11-16 6:{i:02d}:00 PM MST",
                end=f"2026-11-16 6:{i:02d}:50 PM MST",
                start_turn=200 + i, return_turn=201 + i,
                extra=["--thought-in-flight", "true"] if i == 1 else None,
            )
            self.confirm(self.entries()[-1]["id"])
        st = self.run_cmd(["status"])
        self.assertIn("main streak:      0 / 5", st.stdout)
        self.assertIn("long-mute streak: 5 / 5  TARGET MET", st.stdout)
        self.assertNotIn("main streak:      5 / 5", st.stdout)

    def test_status_markdown_written(self):
        self.run_cmd(["seed"])
        self.run_cmd(["status"])
        text = self.status_md.read_text(encoding="utf-8")
        self.assertIn("Main streak", text)
        self.assertIn("IP-20261116-001", text)
        self.assertIn("miss", text)
        self.assertIn("iris_result", text)

    def test_parse_unpadded_times_for_reclassify(self):
        # Imported against the temp env; load the module by path.
        import importlib.util
        spec = importlib.util.spec_from_file_location("interruption_pass", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        dt = mod.parse_time("2026-11-16 6:13:13 PM MST")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.hour, 18)
        self.assertEqual(dt.minute, 13)
        self.assertEqual(dt.second, 13)
        iso = mod.parse_time("2026-11-16T18:13:13.975236-07:00")
        self.assertEqual(iso.hour, 18)

    def test_real_ledger_path_is_not_used(self):
        real = ROOT / "ai-memory" / "interruption_pass_ledger.jsonl"
        before = real.read_bytes() if real.exists() else None
        self.record()
        after = real.read_bytes() if real.exists() else None
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
