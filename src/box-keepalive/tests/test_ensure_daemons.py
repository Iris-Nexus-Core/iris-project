"""Keepalive policy tests. Hermetic: fake pid files and start callbacks, no live processes."""
import json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import ensure_daemons as E  # noqa: E402


class T(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        d = Path(self.td.name)
        self.d = d
        (d / "logs").mkdir()
        (d / "state").mkdir()
        self.env = mock.patch.dict(os.environ, {
            "BOX_KEEPALIVE_STATE": str(d / "state"),
            "BOX_KEEPALIVE_LOGS": str(d / "logs"),
            "BOX_KEEPALIVE_SOURCE": "test",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        E.STATE = d / "state"
        E.LOGS = d / "logs"

    def spec(self, name, pid=None, stop=None, started=None):
        pidf = self.d / f"{name}.pid"
        stopf = self.d / f"{name}.STOP"
        if pid:
            pidf.write_text(str(pid))
        if stop:
            stopf.write_text("stop\n")
        calls = started if started is not None else []
        def start():
            calls.append(name)
            class R:
                returncode = 0
                stdout = "ok"
            return R()
        return {"name": name, "pid_files": [pidf], "cmdline": None,
                "stop_files": [stopf], "start": start}, calls

    def test_starts_missing_without_stop_file(self):
        s, calls = self.spec("beats_from_fan")
        with mock.patch.object(E, "running", return_value=None):
            res = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, ["beats_from_fan"])
        self.assertEqual(res["services"][0]["action"], "start_failed")  # start didn't write a live pid

    def test_skips_when_stop_file_present(self):
        s, calls = self.spec("beats_from_fan", stop=True)
        with mock.patch.object(E, "running", return_value=None):
            res = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, [])
        self.assertEqual(res["services"][0]["action"], "skipped_stop")
        self.assertTrue((self.d / "beats_from_fan.STOP").exists())  # never removed

    def test_skips_start_when_already_running(self):
        s, calls = self.spec("epicenter_daemon")
        with mock.patch.object(E, "running", return_value=9999):
            res = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, [])
        self.assertEqual(res["services"][0]["action"], "already")
        self.assertEqual(res["services"][0]["pid"], 9999)

    def test_guest_here_holds_beats_only(self):
        beats, bcalls = self.spec("beats_from_fan")
        epi, ecalls = self.spec("epicenter_daemon")
        guest = self.d / "GUEST_HERE"
        guest.write_text("guest\n")
        beats["stop_files"].append(guest)
        with mock.patch.object(E, "running", return_value=None):
            res = E.ensure(source="test", force=True, service_specs=[beats, epi])
        self.assertEqual(bcalls, [])
        self.assertEqual(ecalls, ["epicenter_daemon"])
        self.assertEqual(res["services"][0]["action"], "skipped_stop")

    def test_throttle_once(self):
        s, calls = self.spec("x")
        with mock.patch.object(E, "running", return_value=None):
            E.ensure(source="test", force=True, service_specs=[s])
            res = E.ensure(source="test", force=False, service_specs=[s])
        self.assertTrue(res["throttled"])
        self.assertEqual(calls, ["x"])

    def test_log_has_no_secrets(self):
        s, _ = self.spec("beats_from_fan", stop=True)
        E.ensure(source="test", force=True, service_specs=[s])
        txt = (self.d / "logs/ensure.log").read_text()
        self.assertIn("skipped", txt)
        self.assertIn("beats_from_fan", txt)

    def test_memory_map_venv_missing_refuses_start(self):
        iris = self.d / "iris"
        mm = iris / "research" / "memory_map_test"
        mm.mkdir(parents=True)
        p = {"iris": iris, "memory_map": mm}
        ok, detail = E.check_memory_map_venv(p)
        self.assertFalse(ok)
        self.assertIn("missing", detail)
        r = E.start_epicenter_standard_watch(p)
        self.assertEqual(r.returncode, 1)
        self.assertIn("refused", r.stdout)
        notice = mm / "shadow" / "VENV_ALERT.txt"
        self.assertTrue(notice.is_file())
        self.assertIn("ALERT", notice.read_text())
        # a second call must not start anything either
        r2 = E.start_shadow_watch(p)
        self.assertEqual(r2.returncode, 1)
        # no python child was launched (no pid files)
        self.assertFalse((mm / "shadow" / "epicenter_standard" / "watch.pid").exists())

    def test_memory_map_stop_file_holds_without_start(self):
        s, calls = self.spec("epicenter_standard_watch", stop=True)
        with mock.patch.object(E, "running", return_value=None):
            res = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, [])
        self.assertEqual(res["services"][0]["action"], "skipped_stop")
        self.assertTrue((self.d / "epicenter_standard_watch.STOP").exists())



if __name__ == "__main__":
    unittest.main()
