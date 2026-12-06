"""Simulated tests for pc/cortex_duties.py decision logic (no PC, no browser)."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc"))
import cortex_duties as c


class T(unittest.TestCase):
    def w(self, t=1000.0):
        w = c.new_watch(); c.call_open(w, t); return w

    def test_no_call_no_launch(self):
        self.assertIsNone(c.decide(c.new_watch(), 1000, False, True, False))

    def test_call_start_unlinked_launches_once(self):
        w = self.w()
        self.assertEqual(c.decide(w, 1000, False, True, False), "launch")
        self.assertIsNone(c.decide(w, 1001, False, True, False))      # link not up yet: no second tab
        self.assertIsNone(c.decide(w, 1015, False, True, False))      # still inside grace

    def test_linked_means_no_launch_and_resets(self):
        w = self.w()
        self.assertIsNone(c.decide(w, 1000, True, True, False))
        self.assertEqual(w["attempts"], 0)

    def test_tab_closed_relaunches_once_then_backs_off(self):
        w = self.w()
        c.decide(w, 1000, False, True, False)          # launch 1
        c.decide(w, 1005, True, True, False)           # linked
        self.assertIsNone(c.decide(w, 1100, False, True, False)) if False else None
        # tab closed at 1100: first poll starts the clock; with attempts reset it relaunches immediately
        self.assertEqual(c.decide(w, 1100, False, True, False), "launch")
        self.assertIsNone(c.decide(w, 1105, False, True, False))
        self.assertIsNone(c.decide(w, 1119, False, True, False))      # grace 20 s and backoff
        self.assertEqual(c.decide(w, 1121, False, True, False), "launch")
        self.assertIsNone(c.decide(w, 1130, False, True, False))

    def test_attempt_cap(self):
        w = self.w(); t = 1000.0; n = 0
        for i in range(400):
            if c.decide(w, t, False, True, False) == "launch": n += 1
            t += 5
        self.assertEqual(n, c.MAX_ATTEMPTS)

    def test_guest_and_dead_host_do_not_launch(self):
        w = self.w()
        self.assertIsNone(c.decide(w, 1000, False, True, True))
        self.assertIsNone(c.decide(w, 1000, False, False, False))

    def test_call_end_stops_watch(self):
        w = self.w(); c.call_end(w)
        self.assertIsNone(c.decide(w, 1000, False, True, False))

    def test_failsafe_expiry(self):
        w = self.w(1000.0)
        self.assertIsNone(c.decide(w, 1000 + c.CALL_MAX_S + 1, False, True, False))
        self.assertFalse(w["call_open"])

    def test_repeat_start_does_not_reset_attempts(self):
        w = self.w(); c.decide(w, 1000, False, True, False); c.call_open(w, 1010)
        self.assertEqual(w["attempts"], 1)

    def test_tick_launch_via_hooks(self):
        d = c.Duties(); d.state = {}
        c.host_status_orig = c.host_status
        c.host_status = lambda: (True, False)
        try:
            c.STATE_FILE = Path("/tmp/_cw.json"); c.OFF_FILE = Path("/tmp/_nooff")
            d.on_cmd("start", 1000.0)
            calls = []
            r = d.tick(1000.0, opener=lambda: calls.append(1) or True, services=lambda s, n: {})
            r2 = d.tick(1001.0, opener=lambda: calls.append(1) or True, services=lambda s, n: {})
            self.assertEqual(len(calls), 1); self.assertEqual(r["action"], "launch"); self.assertIsNone(r2["action"])
        finally:
            c.host_status = c.host_status_orig


    def test_iriscapture_first_then_page_fallback(self):
        d = c.Duties(); d._save = lambda: None
        c.call_open(d.watch, 1000); d.watch["app_ok"] = True
        opened = []
        svc = lambda st, now: {}
        orig = c.host_status
        try:
            c.host_status = lambda: (True, False)
            d.tick(1000, opener=lambda: opened.append(1) or True, services=svc)
            self.assertEqual(opened, [])                 # attempt 1 = IrisCapture, no browser
            d.tick(1010, opener=lambda: opened.append(1) or True, services=svc)
            self.assertEqual(opened, [])                 # inside grace
            d.tick(1025, opener=lambda: opened.append(1) or True, services=svc)
            self.assertEqual(opened, [1])                # not linked after grace -> Brave page fallback
        finally:
            c.host_status = orig

    def test_no_app_opens_page_immediately(self):
        d = c.Duties(); d._save = lambda: None
        c.call_open(d.watch, 1000); d.watch["app_ok"] = False
        opened = []
        orig = c.host_status
        try:
            c.host_status = lambda: (True, False)
            d.tick(1000, opener=lambda: opened.append(1) or True, services=lambda st, now: {})
            self.assertEqual(opened, [1])
        finally:
            c.host_status = orig

    def test_primary_flag_skips_page_even_after_grace(self):
        d = c.Duties(); d._save = lambda: None
        c.call_open(d.watch, 1000); d.watch["app_ok"] = True
        opened = []
        orig, origp = c.host_status, c.PRIMARY
        class Fake:
            def exists(self): return True
        try:
            c.host_status = lambda: (True, False)
            c.PRIMARY = Fake()
            d.tick(1000, opener=lambda: opened.append(1) or True, services=lambda st, now: {})
            d.tick(1025, opener=lambda: opened.append(1) or True, services=lambda st, now: {})
            self.assertEqual(opened, [])
        finally:
            c.host_status = orig
            c.PRIMARY = origp

if __name__ == "__main__":
    unittest.main()
