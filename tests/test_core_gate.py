"""Tests for core_gate.py. All work uses temp copies; never the real core files."""
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPT = ROOT / "core" / "core_gate.py"

REAL_CORE = [
    ROOT / "ai-memory" / "Iris_Core_Identity_v1.md",
    ROOT / "ai-memory" / "HOLISM_PRINCIPLE.md",
    ROOT / "ai-memory" / "IDENTITY_CORE.md",
    ROOT / "ai-memory" / "BELIEF_LAYER.md",
    ROOT / "ai-memory" / "BEHAVIORAL_LAYER.md",
    ROOT / "ai-memory" / "Values_Learned_from_Drayden.md",
    ROOT / "deliverables" / "Iris_Core_Identity_v1.md",
]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def real_snapshot():
    snap = {}
    for p in REAL_CORE:
        if p.exists():
            snap[str(p)] = (sha(p), p.stat().st_size)
    return snap


class CoreGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = real_snapshot()
        cls.assertTrue(cls, cls.before, "real core files should exist so we can confirm they stay unchanged")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.mem = self.tmp / "ai-memory"
        self.mem.mkdir()
        (self.mem / "hot").mkdir()
        # Minimal identity-stack files for a temp manifest (not the real ones).
        self.core = self.mem / "IDENTITY_CORE.md"
        self.core.write_text("identity line one\nidentity line two\n", encoding="utf-8")
        self.copy = self.tmp / "deliverables"
        self.copy.mkdir()
        self.copy_file = self.copy / "IDENTITY_CORE.md"
        self.copy_file.write_text(self.core.read_text(encoding="utf-8"), encoding="utf-8")
        # Bootstrap and pointers just rich enough for source verification in tests
        # that call init-manifest. Most tests write a manifest directly.
        (self.mem / "MEMORY_BOOTSTRAP.md").write_text(
            "These files are **auto-loaded by Iris at session start**\n"
            "- `Iris_Core_Identity_v1.md`\n"
            "- `HOLISM_PRINCIPLE.md`\n"
            "- `IDENTITY_CORE.md`\n"
            "- `BELIEF_LAYER.md`\n"
            "- `BEHAVIORAL_LAYER.md`\n"
            "- `Values_Learned_from_Drayden.md`\n"
            "- `AI_User_Profile.md`, `AI_Learned_Facts.md`\n"
            "Order: Iris_Core_Identity_v1 → HOLISM → IDENTITY_CORE (incl. covenant) "
            "→ BELIEF_LAYER → BEHAVIORAL_LAYER → Values → profile/facts → HOT_START → start view.\n",
            encoding="utf-8",
        )
        (self.mem / "hot" / "pointers.json").write_text(
            json.dumps({
                "entries": [
                    {"n": "identity", "kind": "path",
                     "v": "IDENTITY_CORE.md, BELIEF_LAYER.md, BEHAVIORAL_LAYER.md, Values_Learned_from_Drayden.md"},
                    {"n": "core_identity", "kind": "core",
                     "v": "Iris_Core_Identity_v1.md (PC context\\; box ai-memory/)"},
                ]
            }),
            encoding="utf-8",
        )
        self.manifest = self.mem / "core_files_manifest.json"
        self.queue_md = self.mem / "core_change_queue.md"
        self.queue_jsonl = self.mem / "core_change_queue.jsonl"
        self.log = self.mem / "core_change_log.md"
        self.env = dict(os.environ)
        self.env.update({
            "CORE_GATE_MANIFEST": str(self.manifest),
            "CORE_GATE_QUEUE_MD": str(self.queue_md),
            "CORE_GATE_QUEUE_JSONL": str(self.queue_jsonl),
            "CORE_GATE_LOG": str(self.log),
            "CORE_GATE_BOOTSTRAP": str(self.mem / "MEMORY_BOOTSTRAP.md"),
            "CORE_GATE_POINTERS": str(self.mem / "hot" / "pointers.json"),
        })
        self._write_temp_manifest()

    def tearDown(self):
        after = real_snapshot()
        self.assertEqual(self.before, after, "a test changed a real core file; that is a bug in the tests")

    def _write_temp_manifest(self):
        data = self.core.read_bytes()
        h = hashlib.sha256(data).hexdigest()
        doc = {
            "generated_at": "test",
            "timezone": "America/Phoenix (MST)",
            "source": "test fixture",
            "rule": "queue for discussion",
            "files": [{
                "id": "IDENTITY_CORE",
                "name": "IDENTITY_CORE.md",
                "role": "identity core, including the covenant",
                "box_path": str(self.core),
                "sha256": h,
                "bytes": len(data),
                "copies": [{
                    "location": "box",
                    "path": str(self.copy_file),
                    "sha256": h,
                    "bytes": len(data),
                }, {
                    "location": "pc",
                    "path": r"C:\Users\<PC_USER>\GrokBot-CallCapture\context\Iris_Core_Identity_v1.md",
                    "fetched": False,
                }],
            }],
        }
        self.manifest.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        self.queue_jsonl.write_text("", encoding="utf-8")
        self.log.write_text("# Core-file change log\n\n", encoding="utf-8")

    def run_gate(self, args):
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + args,
            env=self.env, capture_output=True, text=True,
        )

    def test_check_clean(self):
        r = self.run_gate(["check"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PASS", r.stdout)
        self.assertIn("not fetched", r.stdout)

    def test_propose_appends(self):
        r = self.run_gate([
            "propose", "--target", "IDENTITY_CORE.md",
            "--reason", "tighten one sentence",
            "--source-call", "call-test-1",
            "--source-time", "2026-11-16 9:06 PM MST",
            "--change", "replace line two",
        ])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("QUEUED", r.stdout)
        rows = [json.loads(l) for l in self.queue_jsonl.read_text().splitlines() if l.strip()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "proposed")
        self.assertEqual(rows[0]["reason"], "tighten one sentence")
        self.assertEqual(rows[0]["source_call"], "call-test-1")
        self.assertIn("CG-", rows[0]["id"])
        self.assertIn(rows[0]["id"], self.queue_md.read_text(encoding="utf-8"))
        # Core file unchanged by propose.
        self.assertEqual(self.core.read_text(encoding="utf-8"), "identity line one\nidentity line two\n")

    def test_apply_without_approve_refuses(self):
        r = self.run_gate([
            "propose", "--target", str(self.core),
            "--reason", "r", "--source-call", "c", "--source-time", "t",
            "--content-file", str(self._new_content("identity line one\nchanged\n")),
        ])
        self.assertEqual(r.returncode, 0, r.stderr)
        eid = r.stdout.split()[1]
        before = self.core.read_text(encoding="utf-8")
        before_sha = sha(self.core)
        r = self.run_gate(["apply", eid])
        self.assertEqual(r.returncode, 2)
        self.assertIn("REFUSED", r.stderr)
        self.assertEqual(self.core.read_text(encoding="utf-8"), before)
        self.assertEqual(sha(self.core), before_sha)

    def test_approve_records_quote(self):
        r = self.run_gate([
            "propose", "--target", "IDENTITY_CORE",
            "--reason", "r", "--source-call", "c", "--source-time", "t",
            "--change", "a description only",
        ])
        eid = r.stdout.split()[1]
        r = self.run_gate([
            "approve", eid,
            "--quote", "go ahead and make that change",
            "--call-id", "call-abcd",
            "--time", "2026-11-16 9:06 PM MST",
        ])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("APPROVED", r.stdout)
        row = json.loads(self.queue_jsonl.read_text().splitlines()[0])
        self.assertEqual(row["status"], "approved")
        self.assertEqual(row["approval"]["quote"], "go ahead and make that change")
        self.assertEqual(row["approval"]["call_id"], "call-abcd")
        self.assertEqual(row["approval"]["time"], "2026-11-16 9:06 PM MST")
        md = self.queue_md.read_text(encoding="utf-8")
        self.assertIn("go ahead and make that change", md)
        self.assertEqual(self.core.read_text(encoding="utf-8"), "identity line one\nidentity line two\n")

    def test_apply_after_approve_writes_backup_and_protects(self):
        new = self._new_content("identity line one\nchanged line two\n")
        r = self.run_gate([
            "propose", "--target", "IDENTITY_CORE.md",
            "--reason", "update line two",
            "--source-call", "call-1",
            "--source-time", "2026-11-16 9:06 PM MST",
            "--content-file", str(new),
        ])
        eid = r.stdout.split()[1]
        self.run_gate(["approve", eid, "--quote", "yes, do it", "--call-id", "call-1", "--time", "9:06 PM MST"])
        # Start from a-w so apply has to lift and restore protection.
        os.chmod(self.core, os.stat(self.core).st_mode & ~0o222)
        self.assertFalse(os.stat(self.core).st_mode & stat.S_IWUSR)
        r = self.run_gate(["apply", eid])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("APPLIED", r.stdout)
        self.assertEqual(self.core.read_text(encoding="utf-8"), "identity line one\nchanged line two\n")
        # Protection restored.
        self.assertFalse(os.stat(self.core).st_mode & stat.S_IWUSR)
        # Backup exists and holds the old text.
        row = json.loads(self.queue_jsonl.read_text().splitlines()[0])
        backup = Path(row["applied"]["backup"])
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_text(encoding="utf-8"), "identity line one\nidentity line two\n")
        # Manifest updated.
        man = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(man["files"][0]["sha256"], sha(self.core))
        # Log written.
        log = self.log.read_text(encoding="utf-8")
        self.assertIn(eid, log)
        self.assertIn("yes, do it", log)
        # Primary hash was updated in the manifest, so check passes. The copy
        # was not written and still matches its own recorded hash.
        r = self.run_gate(["check"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PASS", r.stdout)
        self.assertIn("no longer matches the primary", r.stdout)
        self.assertEqual(self.copy_file.read_text(encoding="utf-8"), "identity line one\nidentity line two\n")

    def test_apply_diff(self):
        diff = self.tmp / "c.diff"
        # Unified diff from the current file to the new text.
        old = self.tmp / "old.txt"
        new = self.tmp / "new.txt"
        old.write_text(self.core.read_text(encoding="utf-8"), encoding="utf-8")
        new.write_text("identity line one\npatched line two\n", encoding="utf-8")
        pr = subprocess.run(["diff", "-u", str(old), str(new)], capture_output=True, text=True)
        self.assertIn(pr.returncode, (1, 0))
        diff.write_text(pr.stdout, encoding="utf-8")
        r = self.run_gate([
            "propose", "--target", "IDENTITY_CORE.md",
            "--reason", "patch", "--source-call", "c", "--source-time", "t",
            "--diff-file", str(diff),
        ])
        eid = r.stdout.split()[1]
        self.run_gate(["approve", eid, "--quote", "ok", "--call-id", "c", "--time", "t"])
        r = self.run_gate(["apply", eid])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.core.read_text(encoding="utf-8"), "identity line one\npatched line two\n")

    def test_check_unapproved_drift_does_not_revert(self):
        os.chmod(self.core, os.stat(self.core).st_mode | 0o200)
        self.core.write_text("tampered\n", encoding="utf-8")
        r = self.run_gate(["check"])
        self.assertEqual(r.returncode, 1)
        self.assertIn("DRIFT — UNAPPROVED", r.stdout)
        self.assertIn("does not revert", r.stdout)
        # File left as-is.
        self.assertEqual(self.core.read_text(encoding="utf-8"), "tampered\n")

    def test_propose_rejects_non_core(self):
        other = self.mem / "where_we_are.md"
        other.write_text("not core\n", encoding="utf-8")
        r = self.run_gate([
            "propose", "--target", str(other),
            "--reason", "x", "--source-call", "c", "--source-time", "t",
            "--change", "nope",
        ])
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a listed core file", r.stderr)

    def test_approve_requires_quote(self):
        r = self.run_gate([
            "propose", "--target", "IDENTITY_CORE.md",
            "--reason", "r", "--source-call", "c", "--source-time", "t",
            "--change", "d",
        ])
        eid = r.stdout.split()[1]
        r = self.run_gate(["approve", eid, "--quote", "   ", "--call-id", "c", "--time", "t"])
        self.assertEqual(r.returncode, 2)

    def test_real_core_files_untouched(self):
        # Explicit assertion also at end of class via tearDown; this documents the rule.
        self.assertEqual(real_snapshot(), self.before)

    def _new_content(self, text: str) -> Path:
        p = self.tmp / "new_content.md"
        p.write_text(text, encoding="utf-8")
        return p


if __name__ == "__main__":
    unittest.main()
