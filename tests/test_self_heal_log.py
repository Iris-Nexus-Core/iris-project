"""Tests for self_heal_log.py (build item 4). Temp files, temp manifest and a
temp core-gate queue only; never the real log, queue or core files."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPT = ROOT / "jobs" / "base-agent" / "self_heal_log.py"
GATE = ROOT / "core" / "core_gate.py"

WATCHED = [
    ROOT / "ai-memory" / "Iris_Core_Identity_v1.md",
    ROOT / "ai-memory" / "HOLISM_PRINCIPLE.md",
    ROOT / "ai-memory" / "IDENTITY_CORE.md",
    ROOT / "ai-memory" / "BELIEF_LAYER.md",
    ROOT / "ai-memory" / "BEHAVIORAL_LAYER.md",
    ROOT / "ai-memory" / "Values_Learned_from_Drayden.md",
    ROOT / "deliverables" / "Iris_Core_Identity_v1.md",
    ROOT / "ai-memory" / "core_change_queue.jsonl",
    ROOT / "ai-memory" / "core_change_queue.md",
    ROOT / "ai-memory" / "core_change_log.md",
    ROOT / "ai-memory" / "core_files_manifest.json",
    ROOT / "ai-memory" / "self_heal_log.jsonl",
    ROOT / "ai-memory" / "self_heal_tracked.json",
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def snap():
    return {str(p): sha(p) for p in WATCHED if p.exists()}


class SelfHealLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = snap()

    @classmethod
    def tearDownClass(cls):
        assert snap() == cls.before, "a real file changed during the self-heal tests"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.mem = self.tmp / "ai-memory"
        self.mem.mkdir()
        self.core = self.mem / "IDENTITY_CORE.md"
        self.core.write_text("identity line one\nidentity line two\n", encoding="utf-8")
        self.noncore = self.tmp / "tool.py"
        self.noncore.write_text("x = 1\ny = 2\n", encoding="utf-8")
        manifest = {"generated_at": "test", "files": [{
            "id": "IDENTITY_CORE", "name": "IDENTITY_CORE.md", "box_path": str(self.core),
            "sha256": sha(self.core), "copies": []}]}
        (self.mem / "manifest.json").write_text(json.dumps(manifest))
        self.env = dict(os.environ,
                        SELF_HEAL_LOG=str(self.mem / "self_heal_log.jsonl"),
                        SELF_HEAL_MD=str(self.mem / "self_heal_log.md"),
                        SELF_HEAL_TRACKED=str(self.mem / "tracked.json"),
                        SELF_HEAL_CORE_GATE=str(GATE),
                        CORE_GATE_MANIFEST=str(self.mem / "manifest.json"),
                        CORE_GATE_QUEUE_MD=str(self.mem / "queue.md"),
                        CORE_GATE_QUEUE_JSONL=str(self.mem / "queue.jsonl"),
                        CORE_GATE_LOG=str(self.mem / "core_log.md"),
                        CORE_GATE_BOOTSTRAP=str(self.mem / "MEMORY_BOOTSTRAP.md"),
                        CORE_GATE_POINTERS=str(self.mem / "pointers.json"))
        self.new = self.tmp / "new.txt"

    def cli(self, *args, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=self.env)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def rows(self):
        p = self.mem / "self_heal_log.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    WHY = ["--noticed", "y was off by one on call abc turn 12", "--reasoning", "y must equal x + 1",
           "--trigger", "call abc turn 12"]

    def test_heal_apply_noncore_logs_diff_reasoning_hashes_backup(self):
        self.new.write_text("x = 1\ny = 3\n")
        before = sha(self.noncore)
        self.cli("heal", "--target", str(self.noncore), "--content-file", str(self.new), "--apply", *self.WHY)
        self.assertEqual(self.noncore.read_text(), "x = 1\ny = 3\n")
        r = self.rows()[-1]
        self.assertEqual(r["status"], "applied")
        self.assertIn("-y = 2", r["diff"])
        self.assertIn("+y = 3", r["diff"])
        self.assertEqual(r["noticed"], "y was off by one on call abc turn 12")
        self.assertEqual(r["reasoning"], "y must equal x + 1")
        self.assertEqual(r["trigger_source"], "call abc turn 12")
        self.assertEqual(r["before_sha256"], before)
        self.assertEqual(r["after_sha256"], sha(self.noncore))
        self.assertTrue(r["ts"].endswith("MST"))
        self.assertIn("-07:00", r["ts_iso"])
        self.assertEqual(Path(r["backup_path"]).read_text(), "x = 1\ny = 2\n")
        md = (self.mem / "self_heal_log.md").read_text()
        self.assertIn("```diff", md)
        self.assertIn("y must equal x + 1", md)

    def test_heal_without_apply_only_proposes(self):
        self.new.write_text("x = 1\ny = 3\n")
        self.cli("heal", "--target", str(self.noncore), "--content-file", str(self.new), *self.WHY)
        self.assertEqual(self.noncore.read_text(), "x = 1\ny = 2\n")
        self.assertEqual(self.rows()[-1]["status"], "proposed")

    def test_core_target_routes_to_gate_and_never_applies(self):
        before = sha(self.core)
        self.new.write_text("identity line one\nCHANGED\n")
        r = self.cli("heal", "--target", str(self.core), "--content-file", str(self.new), "--apply", *self.WHY)
        self.assertIn("NOT applied", r.stdout)
        self.assertEqual(sha(self.core), before)
        row = self.rows()[-1]
        self.assertEqual(row["status"], "routed_to_core_gate")
        self.assertTrue(row["target_is_core"])
        self.assertFalse(row["applied"])
        self.assertEqual(row["gate_status"], "proposed")
        self.assertTrue(row["core_gate"]["queue_id"].startswith("CG-"))
        q = [json.loads(x) for x in (self.mem / "queue.jsonl").read_text().splitlines()]
        self.assertEqual(q[-1]["status"], "proposed")
        self.assertEqual(q[-1]["id"], row["core_gate"]["queue_id"])
        self.assertIn("self-heal (routed)", q[-1]["reason"])
        self.assertIn("+CHANGED", row["diff"])

    def test_missing_manifest_fails_closed(self):
        self.env["CORE_GATE_MANIFEST"] = str(self.tmp / "nope.json")
        self.new.write_text("x = 1\ny = 3\n")
        self.cli("heal", "--target", str(self.noncore), "--content-file", str(self.new), "--apply", *self.WHY, ok=False)
        self.assertEqual(self.noncore.read_text(), "x = 1\ny = 2\n")
        self.assertEqual(self.rows()[-1]["status"], "routed_to_core_gate")

    def test_reasoning_required(self):
        self.new.write_text("x = 9\n")
        r = self.cli("heal", "--target", str(self.noncore), "--content-file", str(self.new), "--apply",
                     "--noticed", " ", "--reasoning", "r", "--trigger", "t", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.noncore.read_text(), "x = 1\ny = 2\n")
        self.assertEqual(self.rows(), [])

    def test_record_after_the_fact_and_core_refused(self):
        bak = self.tmp / "tool.py.bak"
        bak.write_text(self.noncore.read_text())
        self.noncore.write_text("x = 1\ny = 2\nz = 3\n")
        self.cli("record", "--target", str(self.noncore), "--before-file", str(bak), *self.WHY)
        self.assertIn("+z = 3", self.rows()[-1]["diff"])
        cbak = self.tmp / "core.bak"
        cbak.write_text(self.core.read_text())
        r = self.cli("record", "--target", str(self.core), "--before-file", str(cbak), *self.WHY, ok=False)
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.rows()[-1]["status"], "refused_core")

    def test_check_flags_unlogged_edit_and_passes_after_logging(self):
        self.cli("track", str(self.noncore))
        self.assertIn("PASS", self.cli("check").stdout)
        bak = self.tmp / "tool.py.bak"
        bak.write_text(self.noncore.read_text())
        self.noncore.write_text("x = 5\ny = 2\n")  # hidden repair
        r = self.cli("check", ok=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("UNLOGGED", r.stdout)
        self.cli("record", "--target", str(self.noncore), "--before-file", str(bak), *self.WHY)
        self.assertIn("PASS", self.cli("check").stdout)

    def test_heal_apply_rebaselines_tracked_file(self):
        self.cli("track", str(self.noncore))
        self.new.write_text("x = 1\ny = 4\n")
        self.cli("heal", "--target", str(self.noncore), "--content-file", str(self.new), "--apply", *self.WHY)
        self.assertIn("PASS", self.cli("check").stdout)

    def test_acknowledge_other_process_change(self):
        self.cli("track", str(self.noncore))
        self.noncore.write_text("x = 1\n")
        self.cli("check", ok=False)
        self.cli("acknowledge", "--path", str(self.noncore), "--reason", "close-out rewrote it")
        row = self.rows()[-1]
        self.assertEqual(row["status"], "acknowledged")
        self.assertIn("diff not reconstructable", row["diff_note"])
        self.assertIn("PASS", self.cli("check").stdout)

    def test_track_refuses_core_files(self):
        r = self.cli("track", str(self.core), ok=False)
        self.assertEqual(r.returncode, 3)

    def test_chain_append_only_and_tamper_detected(self):
        for i in range(3):
            self.new.write_text(f"x = 1\ny = {10 + i}\n")
            self.cli("heal", "--target", str(self.noncore), "--content-file", str(self.new), "--apply", *self.WHY)
        rows = self.rows()
        self.assertEqual([r["seq"] for r in rows], [1, 2, 3])
        self.assertEqual(rows[1]["prev_entry_sha256"], rows[0]["entry_sha256"])
        self.assertIn("OK (3 entries)", self.cli("verify").stdout)
        p = self.mem / "self_heal_log.jsonl"
        lines = p.read_text().splitlines()
        r1 = json.loads(lines[1]); r1["reasoning"] = "rewritten later"
        lines[1] = json.dumps(r1)
        p.write_text("\n".join(lines) + "\n")
        r = self.cli("verify", ok=False)
        self.assertIn("broken at", r.stdout)

    def test_no_change_logged_not_written(self):
        self.new.write_text(self.noncore.read_text())
        mtime = self.noncore.stat().st_mtime_ns
        self.cli("heal", "--target", str(self.noncore), "--content-file", str(self.new), "--apply", *self.WHY)
        self.assertEqual(self.rows()[-1]["status"], "no_change")
        self.assertEqual(self.noncore.stat().st_mtime_ns, mtime)


if __name__ == "__main__":
    unittest.main(verbosity=2)
