"""Tests for paths.py, the project-root constant (code review roadmap Stage 2, 2026-11-24).
Run: cd <project root> && python3 -B -m unittest discover -s tests -p test_paths.py -v"""
import os, subprocess, sys, tempfile, unittest, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATHS = ROOT / "paths.py"

SNIPPET = '''import importlib.util as _ilu
from pathlib import Path
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
print(PROJECT_ROOT); print(_PM.JOBS)
'''


def run_py(code, env_extra=None, cwd=None, script=None):
    env = {k: v for k, v in os.environ.items() if k != "IRIS_PROJECT_ROOT"}
    env.update(env_extra or {})
    cmd = [sys.executable, "-B", str(script)] if script else [sys.executable, "-B", "-c", code]
    return subprocess.run(cmd, env=env, cwd=cwd or "/", capture_output=True, text=True, timeout=30)


class TestPaths(unittest.TestCase):
    def load(self, env_extra=None):
        code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); import paths; print(paths.PROJECT_ROOT); print(paths.AI_MEMORY); print(paths.TRANSCRIPTS); print(paths.HOT); print(paths.JOBS)"
        cp = run_py(code, env_extra)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp.stdout.split("\n")[:5]

    def test_default_root_is_folder_of_paths_py(self):
        root, mem, tr, hot, jobs = self.load()
        self.assertEqual(Path(root), ROOT)
        self.assertEqual(Path(root), PATHS.resolve().parent)
        self.assertTrue((Path(root) / "ai-memory").is_dir())

    def test_root_matches_old_literal(self):
        # The old hard-coded value; the constant must equal it on this box.
        self.assertEqual(self.load()[0], "/workspace/iris")

    def test_derived_constants(self):
        root, mem, tr, hot, jobs = map(Path, self.load())
        self.assertEqual(mem, root / "ai-memory")
        self.assertEqual(tr, root / "ai-memory" / "transcripts")
        self.assertEqual(hot, root / "ai-memory" / "hot")
        self.assertEqual(jobs, root / "jobs")
        for p in (mem, tr, hot, jobs):
            self.assertTrue(p.is_dir(), p)

    def test_old_symlink_resolves_to_same_root(self):
        link = Path("/workspace/opentrain")
        if not link.is_symlink():
            self.skipTest("/workspace/opentrain symlink not present")
        code = "import sys; sys.path.insert(0, '/workspace/opentrain'); import paths; print(paths.PROJECT_ROOT)"
        cp = run_py(code)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(cp.stdout.strip(), str(ROOT))

    def test_env_override(self):
        with tempfile.TemporaryDirectory() as td:
            root, mem, tr, hot, jobs = self.load({"IRIS_PROJECT_ROOT": td})
            self.assertEqual(root, td)
            self.assertEqual(jobs, str(Path(td) / "jobs"))

    def test_empty_env_override_is_ignored(self):
        self.assertEqual(self.load({"IRIS_PROJECT_ROOT": "  "})[0], str(ROOT))

    def test_no_personal_data_constants(self):
        import ast
        names = {t.id for n in ast.walk(ast.parse(PATHS.read_text())) if isinstance(n, (ast.Assign, ast.AnnAssign))
                 for t in ([n.target] if isinstance(n, ast.AnnAssign) else n.targets) if isinstance(t, ast.Name)}
        for bad in ("TAX", "WAGE", "RESUME", "CAREER", "USAGE"):
            self.assertFalse([x for x in names if bad in x.upper()], bad)
        self.assertNotIn("/workspace/", PATHS.read_text().split('"""', 2)[2])  # no literal root in code

    def test_subfolder_snippet_finds_root_and_skips_other_paths_py(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td) / "proj"
            (t / "ai-memory").mkdir(parents=True)
            shutil.copy(PATHS, t / "paths.py")
            deep = t / "jobs" / "x" / "tools"
            deep.mkdir(parents=True)
            (t / "jobs" / "x" / "paths.py").write_text("raise SystemExit('wrong paths.py')\n")  # decoy, like pilot-agent
            (deep / "s.py").write_text(SNIPPET)
            cp = run_py(None, script=deep / "s.py", cwd=str(deep))
            self.assertEqual(cp.returncode, 0, cp.stderr)
            self.assertEqual(cp.stdout.split("\n")[:2], [str(t.resolve()), str(t.resolve() / "jobs")])

    def test_subfolder_snippet_in_real_tree(self):
        d = ROOT / "jobs"
        code = SNIPPET.replace("__file__", repr(str(d / "anti-interruption-toggle" / "tools" / "verify_off.py")))
        cp = run_py(code)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(cp.stdout.split("\n")[0], str(ROOT))


if __name__ == "__main__":
    unittest.main()
