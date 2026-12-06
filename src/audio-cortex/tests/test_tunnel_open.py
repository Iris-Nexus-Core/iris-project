"""cortex_tunnel.py and open_page.py with a FAKE cloudflared (no network, no real tunnel)."""
import importlib
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def fake(d, registered):
    p = Path(d) / "fake-cloudflared"
    lines = ["#!/bin/sh", 'echo "INF |  https://fake-name-for-test.trycloudflare.com  |"']
    if registered:
        lines.append('echo "INF Registered tunnel connection connIndex=0"')
    lines.append("exec sleep 30")
    p.write_text("\n".join(lines) + "\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


class TestTunnel(unittest.TestCase):
    def load(self, registered):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        os.environ.update(CLOUDFLARED_BIN=str(fake(d, registered)), IRIS_CORTEX_TUNNEL_STATE=str(Path(d) / "t.json"),
                          IRIS_CORTEX_TUNNEL_LOG=str(Path(d) / "t.log"))
        import cortex_tunnel
        return importlib.reload(cortex_tunnel)

    def test_success_only_when_edge_connection_registered(self):
        T = self.load(True)
        s = T.start(wait=10)
        self.addCleanup(T.stop)
        self.assertTrue(s["url"].endswith(".trycloudflare.com"))
        self.assertEqual(T.start(wait=10)["pid"], s["pid"], "second start reuses the running tunnel")
        self.assertTrue(T.stop())
        self.assertIsNone(T.read_state())

    def test_name_without_edge_connection_is_reported_as_failure(self):
        T = self.load(False)
        with self.assertRaises(RuntimeError) as cm:
            T.start(wait=3)
        self.assertIn("could not connect", str(cm.exception))
        self.assertIsNone(T.read_state())

    def test_stop_only_touches_its_own_process(self):
        T = self.load(True)
        self.assertFalse(T.stop(), "nothing started: nothing stopped")

    def test_open_page_refuses_without_tunnel_and_hides_ticket_by_default(self):
        T = self.load(True)
        import open_page
        importlib.reload(open_page)
        with self.assertRaises(SystemExit):
            open_page.build()
        s = T.start(wait=10)
        self.addCleanup(T.stop)
        T.healthy = lambda url, timeout=8: True
        open_page.T = T
        url, cmd = open_page.build()
        self.assertIn("<ticket-hidden>", url)
        self.assertTrue(cmd.startswith("Start-Process '"))
        self.assertNotIn("&&", cmd)
        url2, _ = open_page.build(ttl=60, reveal=True)
        self.assertRegex(url2, r"/#t=v1\.\d+\.[0-9a-f]{16}\.[0-9a-f]{32}$")


if __name__ == "__main__":
    unittest.main()
