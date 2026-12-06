"""Runs the node tests (tests/test_web.js) as part of the Python suite."""
import shutil, subprocess, unittest
from pathlib import Path

class TestWebModules(unittest.TestCase):
    def test_node_suite(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        r = subprocess.run([node, "--test", str(Path(__file__).with_name("test_web.js"))], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1500:])

if __name__ == "__main__":
    unittest.main()
