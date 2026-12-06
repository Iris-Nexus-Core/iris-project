"""Tests for the paths.py fallback loader in the 9 portable modules (2026-11-24, Drayden t2607u).
Each module asks paths.py for the project root first; when paths.py is not found above the file,
or cannot be loaded, it falls back to its own folder or config search, so a copied module still works.
Run: cd <project root> && python3 -B -m unittest discover -s tests -p test_paths_fallback.py -v"""
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRUB = ("IRIS_PROJECT_ROOT", "IRIS_WARM_DIR", "IRIS_OBS_DIR", "STALL_LEDGER", "ANTI_INTERRUPTION_SCAFFOLD_ENABLED",
         "ANTI_INTERRUPTION_SCAFFOLD_CONFIG", "PERCEPTION_SPLIT_ENABLED", "PERCEPTION_SPLIT_CONFIG")
# (module file, constant, value inside the project (relative to root), fallback (relative to the module's folder) or None, companions to copy)
MODS = [
    ("jobs/anti-interruption-toggle/src/scaffold_toggle.py", "MASTER_PATH", "config/anti_interruption_scaffold.json", None, []),
    ("jobs/base-agent/scaffold_toggle.py", "MASTER_PATH", "config/anti_interruption_scaffold.json", None, []),
    ("jobs/base-agent/staged-stall-rule/scaffold_toggle.py", "MASTER_PATH", "config/anti_interruption_scaffold.json", None, []),
    ("jobs/base-agent/stall_rule.py", "LEDGER_DEFAULT", "ai-memory/stall_events.jsonl", "stall_events.jsonl", ["scaffold_toggle.py"]),
    ("jobs/base-agent/staged-stall-rule/stall_rule.py", "LEDGER_DEFAULT", "ai-memory/stall_events.jsonl", "stall_events.jsonl", ["scaffold_toggle.py"]),
    ("perception/perception_flag.py", "MASTER_PATH", "config/perception_split.json", "perception_split.json", []),
    ("ai-memory/digest_lib/perception_flag.py", "MASTER_PATH", "config/perception_split.json", "perception_split.json", []),
    ("core/post_interaction_capture.py", "DEFAULT_WARM", "ai-memory/warm", "ai-memory/warm", []),
    ("core/observable_log.py", "DEFAULT_DIR", "ai-memory/observable", "ai-memory/observable", []),
]


def probe(path, const):
    env = {k: v for k, v in os.environ.items() if k not in SCRUB}
    code = ("import importlib.util, json, sys; from pathlib import Path\n"
            f"p = Path({str(path)!r}); sys.path.insert(0, str(p.parent))\n"
            "s = importlib.util.spec_from_file_location('probe_mod', p); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
            f"v = getattr(m, {const!r})\n"
            "print(json.dumps({'root': None if m.PROJECT_ROOT is None else str(m.PROJECT_ROOT), 'value': None if v is None else str(v)}))")
    cp = subprocess.run([sys.executable, "-B", "-c", code], env=env, cwd="/", capture_output=True, text=True, timeout=60)
    if cp.returncode != 0:
        raise AssertionError(f"{path}: {cp.stderr[-1500:]}")
    return json.loads(cp.stdout.strip().splitlines()[-1])


def copy_mod(rel, dest, companions):
    src = ROOT / rel
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dest / src.name)
    for c in companions:
        shutil.copy(src.parent / c, dest / c)
    return dest / src.name


class TestFallbackLoader(unittest.TestCase):
    def test_in_project_uses_paths_py(self):
        for rel, const, inside, _, _ in MODS:
            with self.subTest(rel):
                r = probe(ROOT / rel, const)
                self.assertEqual(r["root"], str(ROOT))
                self.assertEqual(r["value"], str(ROOT / inside))

    def test_copy_outside_project_falls_back(self):
        for rel, const, _, fallback, comp in MODS:
            with self.subTest(rel), tempfile.TemporaryDirectory() as td:
                p = copy_mod(rel, Path(td) / "loose", comp)
                r = probe(p, const)
                self.assertIsNone(r["root"])
                want = None if fallback is None else str(p.resolve().parent / fallback)
                self.assertEqual(r["value"], want)

    def test_copy_in_other_project_uses_that_root(self):
        for rel, const, inside, _, comp in MODS:
            with self.subTest(rel), tempfile.TemporaryDirectory() as td:
                proj = Path(td).resolve() / "proj"
                (proj / "ai-memory").mkdir(parents=True)
                shutil.copy(ROOT / "paths.py", proj / "paths.py")
                p = copy_mod(rel, proj / Path(rel).parent, comp)
                r = probe(p, const)
                self.assertEqual(r["root"], str(proj))
                self.assertEqual(r["value"], str(proj / inside))

    def test_broken_paths_py_falls_back(self):
        for rel, const, _, fallback, comp in MODS:
            with self.subTest(rel), tempfile.TemporaryDirectory() as td:
                proj = Path(td).resolve() / "proj"
                (proj / "ai-memory").mkdir(parents=True)
                (proj / "paths.py").write_text("raise RuntimeError('broken on purpose')\n")
                p = copy_mod(rel, proj / Path(rel).parent, comp)
                r = probe(p, const)
                self.assertIsNone(r["root"])
                want = None if fallback is None else str(p.resolve().parent / fallback)
                self.assertEqual(r["value"], want)

    def test_scaffold_copy_outside_project_uses_config_folder_search(self):
        env = {k: v for k, v in os.environ.items() if k not in SCRUB}
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            (base / "config").mkdir()
            (base / "config" / "anti_interruption_scaffold.json").write_text(json.dumps({"anti_interruption_scaffold": {"enabled": False}}))
            p = copy_mod("jobs/base-agent/scaffold_toggle.py", base / "pkg", [])
            code = f"import sys; sys.path.insert(0, {str(p.parent)!r}); import scaffold_toggle as s; print(s.enabled(), s.config_path())"
            cp = subprocess.run([sys.executable, "-B", "-c", code], env=env, cwd="/", capture_output=True, text=True, timeout=60)
            self.assertEqual(cp.returncode, 0, cp.stderr)
            self.assertEqual(cp.stdout.split(), ["False", str(base / "config" / "anti_interruption_scaffold.json")])

    def test_perception_copy_outside_project_uses_sibling_file(self):
        env = {k: v for k, v in os.environ.items() if k not in SCRUB}
        with tempfile.TemporaryDirectory() as td:
            p = copy_mod("perception/perception_flag.py", Path(td).resolve() / "pkg", [])
            (p.parent / "perception_split.json").write_text(json.dumps({"perception_split": {"enabled": False}}))
            code = f"import sys; sys.path.insert(0, {str(p.parent)!r}); import perception_flag as f; print(f.config_path())"
            cp = subprocess.run([sys.executable, "-B", "-c", code], env=env, cwd="/", capture_output=True, text=True, timeout=60)
            self.assertEqual(cp.returncode, 0, cp.stderr)
            self.assertEqual(cp.stdout.strip(), str(p.parent / "perception_split.json"))


if __name__ == "__main__":
    unittest.main()
