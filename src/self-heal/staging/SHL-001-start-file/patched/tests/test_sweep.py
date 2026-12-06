"""Tests for the roadmap sweep. Every test builds a temporary fake project; the real
/workspace/opentrain tree is never read or run. Run:
    cd /workspace/opentrain/jobs/roadmap-sweep && python3 -B -m unittest discover -s tests -v
"""
import copy, datetime as dt, hashlib, io, json, os, shutil, sys, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import sweep  # noqa: E402

TODAY = dt.date(2026, 11, 17)
README = "# Fake\nVersion 0.9.0-phase9.\n" + "\n".join(
    [f"| Part{n} | x.py | Phase {n}. thing |" for n in range(1, 5)] +
    [f"## 5{c}. Thing (build phase {n}; added 2026-11-17)" for c, n in zip("cdefg", range(5, 10))]) + \
    "\n## 5c. Conduct (build phase 5; added 2026-11-17)\n"
PASSING_TEST = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n"
ENV_TEST = ("import os, unittest\nclass T(unittest.TestCase):\n    def test_env(self):\n"
            "        self.assertNotIn('BASE_AGENT_BETA_LIVE_SMOKE', os.environ)\n"
            "        self.assertNotIn('XAI_API_KEY', os.environ)\n"
            "        self.assertEqual(os.environ.get('PYTHONDONTWRITEBYTECODE'), '1')\n")
GATE_OK = ("import sys\nprint('freshness-gate at now')\nprint('  WARN [X1] no PC size/sha supplied')\n"
           "print('FRESHNESS GATE: OK (1 warning)')\nsys.exit(0)\n")
GATE_STALE = ("import sys\nprint('  FAIL [D4] digest is STALE: names call-05')\n"
              "print('FRESHNESS GATE: STALE (1 problem). Close-out is NOT finished.')\nsys.exit(1)\n")


def w(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sweep-test-"))
        self.root = self.tmp / "proj"
        self.out = self.tmp / "reports"
        r = self.root
        beta = r / "jobs/base-agent-beta"
        w(beta / "README.md", README)
        w(beta / "FUTURE.md", "future\n")
        w(beta / "base_agent_beta/__init__.py", '__version__ = "0.9.0-phase9"\nBUILD_PHASE = 9\n')
        w(beta / "tests/__init__.py", "")
        for n in range(1, 10):
            w(beta / f"tests/test_phase{n}.py", PASSING_TEST.replace("test_a", f"test_p{n}"))
        w(beta / "tests/test_env.py", ENV_TEST)
        w(r / "jobs/freshness-gate/freshness_gate.py", GATE_OK)
        w(r / "ai-memory/hot/HOT_START.txt", "x" * 1000)
        w(r / "ai-memory/hot/where_we_are.md", "## WHERE WE ARE (2026-11-17)\n- item (2026-11-16)\n- undated item\n")
        w(r / "research/Base_vs_Iris_Audit_2026-11-17.md", "# Audit\n## 4. Findings\n- one\n")
        for f in ("impl.py", "test_impl.py", "doc.md"):
            w(r / "c" / f, "replay here\n")
        w(r / "c/dated.md", "## Replay (added 2026-11-17)\n")
        self.tracker = self.tmp / "patent_candidates.json"
        self.tracker_data = {"_prior_list": "No earlier list.", "candidates": [{
            "id": "PC-1", "name": "Replay rule",
            "implementation": [{"path": "c/impl.py", "regex": "replay"}],
            "tests": [{"path": "c/test_impl.py"}], "docs": [{"path": "c/doc.md"}],
            "dated_records": [{"path": "c/dated.md", "regex": "added 2026"}]}]}
        self.write_tracker()
        self.cfg = {
            "project_root": str(r), "suite_timeout_s": 60,
            "base_agent_beta": {"path": "jobs/base-agent-beta", "phases": list(range(1, 10)), "expected_build_phase": 9,
                                "init_file": "base_agent_beta/__init__.py", "readme": "README.md", "future": "FUTURE.md",
                                "readme_phase_regex": "(?im)^(?:#.*|\\|.*)\\bphase {n}\\b",
                                "phase_test_globs": ["tests/test_phase{n}.py"]},
            "suites": [{"id": "S1", "name": "beta", "path": "jobs/base-agent-beta", "top_level": ".",
                        "min_tests": 10, "max_skipped": 0},
                       {"id": "S9", "name": "absent", "path": "jobs/not-there", "top_level": None}],
            "patent_candidates_file": str(self.tracker),
            "audits": {"first": "research/Base_vs_Iris_Audit_2026-11-17.md", "glob": "research/Base_vs_Iris_Audit_*.md",
                       "findings_regex": "(?im)^#+.*(finding|gap)", "missing_status": "WARN"},
            "drift": {"hot_start": "ai-memory/hot/HOT_START.txt", "hot_start_cap": 16384, "hot_start_warn_pct": 95,
                      "freshness_gate": "jobs/freshness-gate/freshness_gate.py",
                      "freshness_gate_ignore_warnings": ["X1"],
                      "freshness_gate_status_by_exit": {"1": "WARN", "2": "FAIL"},
                      "where_we_are": "ai-memory/hot/where_we_are.md", "stale_days": 14}}
        self.cfg_path = self.tmp / "checks.json"
        self.save_cfg()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_tracker(self):
        self.tracker.write_text(json.dumps(self.tracker_data), encoding="utf-8")

    def save_cfg(self):
        self.cfg_path.write_text(json.dumps(self.cfg), encoding="utf-8")

    def run_sweep(self, *extra):
        self.save_cfg()
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = sweep.main(["--config", str(self.cfg_path), "--out", str(self.out), "--date", TODAY.isoformat(), *extra])
        rep = json.loads((self.out / f"sweep_{TODAY.isoformat()}.json").read_text())
        self.by_id = {r["id"]: r for r in rep["results"]}
        return code, rep, buf.getvalue()

    def status(self, cid):
        return self.by_id[cid]["status"]


class HappyPath(Base):
    def test_all_good_exits_zero(self):
        code, rep, _ = self.run_sweep()
        self.assertEqual(code, 0)
        for cid in ("B1", "B2", "B3", "B4", "S1", "PC-1", "A1", "A2", "D1", "D2", "D3"):
            self.assertEqual(self.status(cid), "PASS", (cid, self.by_id[cid]["reason"]))
        self.assertEqual(self.status("S9"), "WARN")  # absent suite is skipped, not failed
        self.assertEqual(rep["overall"], "WARN")

    def test_suite_counts_recorded(self):
        self.run_sweep()
        d = self.by_id["S1"]["data"]
        self.assertEqual((d["ran"], d["passed"], d["failures"], d["skipped"]), (10, 10, 0, 0))

    def test_child_env_scrubbed(self):
        os.environ["BASE_AGENT_BETA_LIVE_SMOKE"] = "1"
        os.environ["XAI_API_KEY"] = "test-not-a-real-key"
        try:
            self.run_sweep()
        finally:
            os.environ.pop("BASE_AGENT_BETA_LIVE_SMOKE", None)
            os.environ.pop("XAI_API_KEY", None)
        self.assertEqual(self.status("S1"), "PASS", self.by_id["S1"]["reason"])

    def test_key_never_printed(self):
        os.environ["XAI_API_KEY"] = "sk-sentinel-value-123"
        try:
            _, _, out = self.run_sweep()
        finally:
            os.environ.pop("XAI_API_KEY", None)
        for f in self.out.iterdir():
            self.assertNotIn("sk-sentinel-value-123", f.read_text())
        self.assertNotIn("sk-sentinel-value-123", out)


class ReadOnly(Base):
    def snapshot(self):
        snap = {}
        for p in sorted(self.root.rglob("*")):
            if p.is_file():
                snap[str(p)] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        return snap

    def test_project_tree_unchanged_and_no_bytecode(self):
        before = self.snapshot()
        self.run_sweep()
        self.assertEqual(before, self.snapshot())
        self.assertEqual(list(self.root.rglob("__pycache__")), [])

    def test_writes_only_reports(self):
        self.run_sweep()
        names = sorted(p.name for p in self.out.iterdir())
        self.assertEqual(names, ["sweep_2026-11-17.json", "sweep_2026-11-17.md", "sweep_log.jsonl"])


class Base_Agent_Checks(Base):
    def test_missing_phase_test_file_fails(self):
        (self.root / "jobs/base-agent-beta/tests/test_phase8.py").unlink()
        code, _, _ = self.run_sweep("--no-suites")
        self.assertEqual(self.status("B4"), "FAIL")
        self.assertIn("[8]", self.by_id["B4"]["reason"])
        self.assertEqual(code, 1)

    def test_readme_missing_phase_fails(self):
        w(self.root / "jobs/base-agent-beta/README.md", README.replace("build phase 7", "build step seven"))
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("B1"), "FAIL")
        self.assertIn("[7]", self.by_id["B1"]["reason"])

    def test_missing_future_fails(self):
        (self.root / "jobs/base-agent-beta/FUTURE.md").unlink()
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("B2"), "FAIL")

    def test_version_mismatch_fails(self):
        w(self.root / "jobs/base-agent-beta/base_agent_beta/__init__.py", '__version__ = "0.8.0-phase8"\nBUILD_PHASE = 9\n')
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("B3"), "FAIL")

    def test_build_phase_behind_roadmap_fails(self):
        w(self.root / "jobs/base-agent-beta/base_agent_beta/__init__.py", '__version__ = "0.8.0-phase8"\nBUILD_PHASE = 8\n')
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("B3"), "FAIL")
        self.assertIn("expects 9", self.by_id["B3"]["reason"])

    def test_readme_version_drift_warns(self):
        w(self.root / "jobs/base-agent-beta/README.md", README.replace("0.9.0-phase9", "0.8.0-phase8"))
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("B3"), "WARN")


class Suites(Base):
    def test_failing_suite_fails_and_exit_1(self):
        w(self.root / "jobs/base-agent-beta/tests/test_phase3.py",
          "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 2)\n")
        code, rep, _ = self.run_sweep()
        self.assertEqual(self.status("S1"), "FAIL")
        self.assertEqual(self.by_id["S1"]["data"]["failures"], 1)
        self.assertEqual((code, rep["overall"]), (1, "FAIL"))

    def test_fewer_tests_than_floor_fails(self):
        self.cfg["suites"][0]["min_tests"] = 50
        self.run_sweep()
        self.assertEqual(self.status("S1"), "FAIL")
        self.assertIn("floor", self.by_id["S1"]["reason"])

    def test_extra_skips_warn(self):
        w(self.root / "jobs/base-agent-beta/tests/test_skip.py",
          "import unittest\nclass T(unittest.TestCase):\n    @unittest.skip('x')\n    def test_s(self):\n        pass\n")
        self.run_sweep()
        self.assertEqual(self.status("S1"), "WARN")

    def test_suite_added_by_config_only(self):
        w(self.root / "jobs/extra/tests/test_e.py", PASSING_TEST)
        self.cfg["suites"].append({"id": "S7", "name": "extra", "path": "jobs/extra", "top_level": None, "min_tests": 1})
        self.run_sweep()
        self.assertEqual(self.status("S7"), "PASS")

    def test_parse_unittest(self):
        c = sweep.Sweep.parse_unittest("Ran 265 tests in 7.3s\n\nFAILED (failures=2, errors=1, skipped=1)\n")
        self.assertEqual((c["ran"], c["failures"], c["errors"], c["skipped"], c["passed"]), (265, 2, 1, 1, 261))


class Candidates(Base):
    def test_missing_implementation_fails(self):
        (self.root / "c/impl.py").unlink()
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("PC-1"), "FAIL")

    def test_regex_mismatch_fails(self):
        w(self.root / "c/impl.py", "nothing relevant\n")
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("PC-1"), "FAIL")
        self.assertIn("expected text", self.by_id["PC-1"]["reason"])

    def test_missing_dated_record_warns(self):
        w(self.root / "c/dated.md", "no date\n")
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("PC-1"), "WARN")

    def test_missing_tracker_fails(self):
        self.tracker.unlink()
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("P0"), "FAIL")


class Audits(Base):
    def test_missing_first_audit_warns_not_fails(self):
        (self.root / "research/Base_vs_Iris_Audit_2026-11-17.md").unlink()
        code, _, _ = self.run_sweep("--no-suites")
        self.assertEqual((self.status("A1"), self.status("A2")), ("WARN", "WARN"))
        self.assertEqual(code, 0)

    def test_later_audits_found_by_glob(self):
        w(self.root / "research/Base_vs_Iris_Audit_2026-12-01.md", "# A\n## Gaps\n")
        self.run_sweep("--no-suites")
        self.assertEqual(len(self.by_id["A2"]["data"]["files"]), 2)

    def test_audit_without_findings_warns(self):
        w(self.root / "research/Base_vs_Iris_Audit_2026-11-17.md", "# Audit\nin progress\n")
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("A1"), "WARN")


class Drift(Base):
    def test_hot_start_near_cap_warns(self):
        w(self.root / "ai-memory/hot/HOT_START.txt", "x" * 15600)
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("D1"), "WARN")

    def test_hot_start_over_cap_fails(self):
        w(self.root / "ai-memory/hot/HOT_START.txt", "x" * 16385)
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("D1"), "FAIL")

    def test_gate_x1_warning_ignored(self):
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("D2"), "PASS")
        self.assertEqual(self.by_id["D2"]["data"]["ignored_warnings"], ["X1"])

    def test_gate_stale_warns(self):
        w(self.root / "jobs/freshness-gate/freshness_gate.py", GATE_STALE)
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("D2"), "WARN")
        self.assertIn("STALE", self.by_id["D2"]["reason"])

    def test_gate_missing_warns(self):
        (self.root / "jobs/freshness-gate/freshness_gate.py").unlink()
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("D2"), "WARN")

    def test_stale_standing_item_warns(self):
        w(self.root / "ai-memory/hot/where_we_are.md", "## WHERE WE ARE (2026-11-17)\n- old item (2026-10-01)\n- Nov 15 item\n")
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("D3"), "WARN")
        self.assertEqual([s["line"] for s in self.by_id["D3"]["data"]["stale_items"]], [2])

    def test_old_where_we_are_warns(self):
        w(self.root / "ai-memory/hot/where_we_are.md", "## WHERE WE ARE (2026-10-01)\n- item\n")
        self.run_sweep("--no-suites")
        self.assertEqual(self.status("D3"), "WARN")


class History(Base):
    def test_log_line_and_sha(self):
        self.run_sweep("--no-suites")
        lines = (self.out / "sweep_log.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        e = json.loads(lines[0])
        md = (self.out / "sweep_2026-11-17.md").read_bytes()
        self.assertEqual(e["report_sha256"], hashlib.sha256(md).hexdigest())
        for k in ("date", "counts", "overall", "statuses"):
            self.assertIn(k, e)

    def test_second_run_lists_changes(self):
        _, rep1, _ = self.run_sweep("--no-suites")
        self.assertTrue(rep1["changes"]["first_run"])
        w(self.root / "ai-memory/hot/HOT_START.txt", "x" * 16385)       # new FAIL
        (self.root / "research/Base_vs_Iris_Audit_2026-11-17.md").unlink()  # new WARN
        _, rep2, _ = self.run_sweep("--no-suites")
        ch = rep2["changes"]
        self.assertFalse(ch["first_run"])
        self.assertTrue(any(x.startswith("D1") for x in ch["new_fail"]))
        self.assertTrue(any(x.startswith("A1") for x in ch["new_warn"]))
        w(self.root / "ai-memory/hot/HOT_START.txt", "x" * 100)
        _, rep3, _ = self.run_sweep("--no-suites")
        self.assertTrue(any(x.startswith("D1") for x in rep3["changes"]["resolved"]))
        self.assertEqual(len((self.out / "sweep_log.jsonl").read_text().splitlines()), 3)
        self.assertIn("Changes since the previous run", (self.out / "sweep_2026-11-17.md").read_text())


class SourceGuard(unittest.TestCase):
    def test_writes_only_under_out_dir(self):
        src = (HERE / "sweep.py").read_text()
        # every write in the source targets the report folder (md_path, js_path, log)
        import re
        writes = re.findall(r"(\w+)\.write_text\(|open\((\w+), \"a\"", src)
        targets = {a or b for a, b in writes}
        self.assertEqual(targets, {"md_path", "js_path", "log"})
        for bad in ("os.remove", "unlink(", "shutil.", "rename(", "urllib", "socket", "http.client", "requests"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
