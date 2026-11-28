"""Hot cache tests (2026-11-28): append-only, pointer addressing, dedupe, rolling, search. Runs in a temp root; never touches the live cache."""
import importlib.util, os, subprocess, sys, tempfile, unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "hot_cache" / "hot_cache.py"


def load(root, iris):
    os.environ["HOT_CACHE_ROOT"] = str(root); os.environ["HOT_CACHE_IRIS"] = str(iris)
    os.environ.pop("HOT_CACHE_DISABLE", None)
    sp = importlib.util.spec_from_file_location("hc_test_mod", SRC); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
    return m


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.root = Path(self.d.name) / "hot_cache"; self.iris = Path(self.d.name)
        self.m = load(self.root, self.iris)
    def tearDown(self):
        self.d.cleanup()
        for k in ("HOT_CACHE_ROOT", "HOT_CACHE_IRIS", "HOT_CACHE_DISABLE"):
            os.environ.pop(k, None)
    def test_append_pointer_and_dedupe(self):
        body = b"2026-11-28 11:44:53 AM MST  Drayden: go with my intuition\n"
        p, new = self.m.append_record("abcd1234", "relay", body, start="s", end="e")
        self.assertTrue(new)
        self.assertEqual(self.m.read_record(p), body)
        p2, new2 = self.m.append_record("abcd1234", "relay", body)
        self.assertFalse(new2); self.assertEqual(p2["off"], p["off"])
        self.assertEqual(len(self.m.load_ptrs()), 1)
    def test_append_only_and_no_trailing_newline(self):
        a, _ = self.m.append_record("a", "k", b"one")
        before = (self.root / "segments" / a["seg"]).read_bytes()
        b, _ = self.m.append_record("b", "k", b"two\n")
        after = (self.root / "segments" / b["seg"]).read_bytes()
        self.assertTrue(after.startswith(before))
        self.assertEqual(self.m.read_record(a), b"one\n"); self.assertEqual(self.m.read_record(b), b"two\n")
    def test_roll_and_closed_segment_readonly(self):
        self.m.SEG_MAX = 300
        ps = [self.m.append_record(f"id{i}", "k", (f"line {i} " + "x" * 150).encode())[0] for i in range(4)]
        self.assertGreater(len({p["seg"] for p in ps}), 1)
        first = self.root / "segments" / ps[0]["seg"]
        self.assertEqual(first.stat().st_mode & 0o222, 0)
        for p in ps:
            self.assertTrue(self.m.read_record(p).startswith(b"line "))
    def test_disabled_is_noop(self):
        os.environ["HOT_CACHE_DISABLE"] = "1"
        self.assertEqual(self.m.append_record("a", "k", b"x"), ({}, False))
        self.assertFalse((self.root / "pointers.jsonl").exists())
    def test_find_and_recall_via_cli(self):
        self.m.append_record("aaaa1111", "relay", b"2026-11-28 1:00:00 PM MST  Drayden: trust my intuition on the cortex\n", start="2026-11-28 1:00:00 PM MST")
        self.m.append_record("bbbb2222", "relay", b"2026-11-27 1:00:00 PM MST  Iris: unrelated cortex line\n", start="2026-11-27 1:00:00 PM MST")
        env = dict(os.environ)
        out = subprocess.run([sys.executable, str(SRC), "find", "intuition", "cortex"], capture_output=True, text=True, env=env).stdout
        self.assertIn("aaaa1111", out); self.assertNotIn("bbbb2222", out)
        out = subprocess.run([sys.executable, str(SRC), "recall", "intuition", "cortex"], capture_output=True, text=True, env=env).stdout
        self.assertTrue(out.index("aaaa1111") < out.index("bbbb2222"))
        out = subprocess.run([sys.executable, str(SRC), "show", "aaaa", "-g", "intuition"], capture_output=True, text=True, env=env).stdout
        self.assertIn("trust my intuition", out)
        self.assertEqual(subprocess.run([sys.executable, str(SRC), "verify"], capture_output=True, text=True, env=env).returncode, 0)


if __name__ == "__main__":
    unittest.main()
