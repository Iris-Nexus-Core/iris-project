"""Tests for the gated self-heal loop. Temp folders, a temp core manifest and a temp
legacy log only; never the real log, backups, core files or live scripts."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "selfheal.py"
import importlib.util as _ilu  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
LEGACY = PROJECT_ROOT / "jobs" / "base-agent" / "self_heal_log.py"


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.d = Path(self.td.name)
        (self.d / "live").mkdir()
        (self.d / "stage").mkdir()
        self.live = self.d / "live" / "tool.py"
        self.live.write_text("CAP = 16384\n")
        self.staged = self.d / "stage" / "tool.py"
        self.staged.write_text("CAP = 13000\n")
        self.core = self.d / "live" / "IDENTITY_CORE.md"
        self.core.write_text("core\n")
        man = {"files": [{"id": "IDENTITY_CORE", "name": "IDENTITY_CORE.md", "box_path": str(self.core),
                          "sha256": "x", "copies": []}]}
        (self.d / "manifest.json").write_text(json.dumps(man))
        self.env = dict(os.environ, SELF_HEAL_LOOP_DIR=str(self.d / "loop"),
                        CORE_GATE_MANIFEST=str(self.d / "manifest.json"),
                        SELF_HEAL_LEGACY=str(LEGACY), SELF_HEAL_LOG=str(self.d / "legacy.jsonl"),
                        SELF_HEAL_MD=str(self.d / "legacy.md"), SELF_HEAL_TRACKED=str(self.d / "tracked.json"),
                        CORE_GATE_QUEUE_MD=str(self.d / "q.md"), CORE_GATE_QUEUE_JSONL=str(self.d / "q.jsonl"),
                        CORE_GATE_LOG=str(self.d / "cg.md"))

    def cs(self, items=None, verify=None, post=None, name="cs.json"):
        p = self.d / "stage" / name
        p.write_text(json.dumps({"items": items if items is not None else [{"live": str(self.live), "staged": str(self.staged)}],
                                 "verify": verify if verify is not None else [["grep", "-q", "13000", str(self.live)]],
                                 "post_apply": post or []}))
        return p

    def run_(self, *args):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=self.env)
        return r.returncode, r.stdout + r.stderr

    def propose(self, cs=None, statement="I would lower the cap to 13,000 bytes. A larger file loses its middle when read."):
        return self.run_("propose", "--title", "cap", "--category", "start-file-size", "--diagnosis", "too big",
                         "--evidence", "probe report", "--statement", statement, "--changeset", str(cs or self.cs()))

    def approve(self, eid="SHL-001", by="Drayden"):
        return self.run_("approve", eid, "--by", by, "--quote", "yes, go ahead", "--call-id", "8439a962",
                         "--time", "2026-11-17 1:00 PM MST")

    def events(self):
        p = self.d / "loop" / "log" / "self_heal_loop.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()]

    # -- the gate ------------------------------------------------------------
    def test_propose_does_not_write(self):
        code, out = self.propose()
        self.assertEqual(code, 0, out)
        self.assertIn("SHL-001", out)
        self.assertEqual(self.live.read_text(), "CAP = 16384\n")

    def test_apply_refuses_without_approval(self):
        self.propose()
        code, out = self.run_("apply", "SHL-001")
        self.assertEqual(code, 4, out)
        self.assertIn("no recorded approval", out)
        self.assertEqual(self.live.read_text(), "CAP = 16384\n")

    def test_only_drayden_can_approve(self):
        self.propose()
        code, out = self.approve(by="Iris")
        self.assertEqual(code, 2)
        self.assertEqual(self.run_("apply", "SHL-001")[0], 4)

    def test_approve_requires_quote(self):
        self.propose()
        code, _ = self.run_("approve", "SHL-001", "--by", "Drayden", "--quote", "  ", "--call-id", "c", "--time", "t")
        self.assertEqual(code, 2)

    def test_full_cycle_apply_verify_outcome(self):
        self.propose(); self.approve()
        code, out = self.run_("apply", "SHL-001")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.live.read_text(), "CAP = 13000\n")
        backups = list((self.d / "loop" / "backups").glob("SHL-001-*/01__tool.py"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), "CAP = 16384\n")
        self.assertEqual(self.run_("verify", "SHL-001")[0], 0)
        code, out = self.run_("outcome", "SHL-001", "--diagnosis-correct", "yes", "--fix-held", "yes", "--held-check", "3 close-outs")
        self.assertEqual(code, 0, out)
        kinds = [e["kind"] for e in self.events()]
        self.assertEqual(kinds, ["propose", "approve", "apply", "verify", "outcome"])
        self.assertIn("no pending", self.run_("list")[1])
        stats = json.loads(self.run_("stats")[1])
        self.assertEqual(stats["start-file-size"]["fix_held"], 1)

    def test_apply_mirrors_into_legacy_self_heal_log(self):
        self.propose(); self.approve(); self.run_("apply", "SHL-001")
        rows = [json.loads(l) for l in (self.d / "legacy.jsonl").read_text().splitlines()]
        self.assertEqual(rows[-1]["kind"], "record")
        self.assertIn("SHL-001", rows[-1]["noticed"])

    def test_verify_fail_then_rollback_restores(self):
        self.propose(cs=self.cs(verify=[["false"]])); self.approve()
        self.run_("apply", "SHL-001")
        code, out = self.run_("verify", "SHL-001")
        self.assertEqual(code, 7)
        self.assertIn("rollback recommended", out)
        self.assertEqual(self.run_("rollback", "SHL-001", "--reason", "verify failed")[0], 0)
        self.assertEqual(self.live.read_text(), "CAP = 16384\n")
        # a yes covers one attempt: re-apply needs a new approval
        self.assertEqual(self.run_("apply", "SHL-001")[0], 4)

    def test_verify_rollback_on_fail_flag(self):
        self.propose(cs=self.cs(verify=[["false"]])); self.approve(); self.run_("apply", "SHL-001")
        self.run_("verify", "SHL-001", "--rollback-on-fail")
        self.assertEqual(self.live.read_text(), "CAP = 16384\n")
        self.assertEqual(self.events()[-1]["kind"], "rollback")

    def test_backup_only_file_rebuilt_by_post_apply_is_restored_on_rollback(self):
        out = self.d / "live" / "HOT_START.txt"; out.write_text("old start file\n")
        cs = self.d / "stage" / "b.json"
        cs.write_text(json.dumps({"items": [{"live": str(self.live), "staged": str(self.staged)}], "backup_only": [str(out)],
                                  "post_apply": [[sys.executable, "-c", f"open({str(out)!r},'w').write('rebuilt\\n')"]],
                                  "verify": [["true"]]}))
        self.propose(cs=cs); self.approve()
        self.assertEqual(self.run_("apply", "SHL-001")[0], 0)
        self.assertEqual(out.read_text(), "rebuilt\n")
        self.assertEqual(self.run_("rollback", "SHL-001", "--reason", "test")[0], 0)
        self.assertEqual(out.read_text(), "old start file\n")
        self.assertEqual(self.live.read_text(), "CAP = 16384\n")

    def test_post_apply_failure_auto_restores(self):
        self.propose(cs=self.cs(post=[["false"]])); self.approve()
        code, out = self.run_("apply", "SHL-001")
        self.assertEqual(code, 6, out)
        self.assertEqual(self.live.read_text(), "CAP = 16384\n")

    def test_staged_change_after_approval_refused(self):
        self.propose(); self.approve()
        self.staged.write_text("CAP = 1\n")
        code, out = self.run_("apply", "SHL-001")
        self.assertEqual(code, 5, out)
        self.assertEqual(self.live.read_text(), "CAP = 16384\n")

    def test_live_drift_since_proposal_refused(self):
        self.propose(); self.approve()
        self.live.write_text("CAP = 16384  # edited by someone else\n")
        code, out = self.run_("apply", "SHL-001")
        self.assertEqual(code, 5, out)
        self.assertIn("live file changed", out)

    def test_core_file_refused_and_routed_to_core_gate(self):
        st = self.d / "stage" / "IDENTITY_CORE.md"; st.write_text("new core\n")
        code, out = self.propose(cs=self.cs(items=[{"live": str(self.core), "staged": str(st)}], name="core.json"))
        self.assertEqual(code, 3, out)
        self.assertIn("core_gate.py propose", out)
        self.assertEqual(self.core.read_text(), "core\n")

    def test_missing_manifest_fails_closed(self):
        self.env["CORE_GATE_MANIFEST"] = str(self.d / "nope.json")
        code, out = self.propose()
        self.assertEqual(code, 3, out)

    def test_statement_limited_to_two_sentences(self):
        code, out = self.propose(statement="One. Two. Three.")
        self.assertEqual(code, 2)
        self.assertIn("one or two", out)

    def test_evidence_required(self):
        code, _ = self.run_("propose", "--title", "t", "--diagnosis", "d", "--statement", "Do it.",
                            "--changeset", str(self.cs()))
        self.assertEqual(code, 2)

    def test_decline_recorded_and_blocks_apply(self):
        self.propose()
        self.assertEqual(self.run_("decline", "SHL-001", "--by", "Drayden", "--quote", "not now", "--call-id", "c", "--time", "t")[0], 0)
        self.assertEqual(self.run_("apply", "SHL-001")[0], 4)

    def test_chain_detects_tampering_and_blocks_append(self):
        self.propose(); self.approve()
        p = self.d / "loop" / "log" / "self_heal_loop.jsonl"
        lines = p.read_text().splitlines()
        ev = json.loads(lines[0]); ev["diagnosis"] = "rewritten"; lines[0] = json.dumps(ev)
        p.write_text("\n".join(lines) + "\n")
        code, out = self.run_("verify-chain")
        self.assertEqual(code, 1); self.assertIn("BROKEN", out)
        code, out = self.run_("apply", "SHL-001")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.live.read_text(), "CAP = 16384\n")

    def test_log_is_append_only_and_markdown_rendered(self):
        self.propose(); self.approve()
        first = (self.d / "loop" / "log" / "self_heal_loop.jsonl").read_text().splitlines()[0]
        self.run_("apply", "SHL-001")
        self.assertEqual((self.d / "loop" / "log" / "self_heal_loop.jsonl").read_text().splitlines()[0], first)
        md = (self.d / "loop" / "log" / "SELF_HEAL_LOOP.md").read_text()
        self.assertIn("What I would do and why", md)
        self.assertIn("Approved:** Drayden", md)
        self.assertEqual(self.run_("verify-chain")[0], 0)

    def test_list_shows_pending_ask(self):
        self.propose()
        code, out = self.run_("list")
        self.assertIn("SHL-001 [awaiting_approval]", out)
        self.assertIn("lower the cap", out)

    def test_no_autonomous_apply_path(self):
        src = SCRIPT.read_text()
        self.assertIn('APPROVERS = {"Drayden"}', src)
        self.assertNotIn("--auto", src)
        self.assertNotIn("--force", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
