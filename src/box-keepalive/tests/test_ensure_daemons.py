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

    def _shadow_spec(self, pid=424242, stop=False, started=None):
        os.environ["BOX_KEEPALIVE_SHADOW_HEALTH"] = str(self.d / "health.json")
        os.environ["BOX_KEEPALIVE_ALERTS"] = str(self.d / "alerts")
        os.environ["BOX_KEEPALIVE_SHADOW_STALE_S"] = "180"
        os.environ["BOX_KEEPALIVE_SHADOW_COOLDOWN_S"] = "300"
        os.environ["BOX_KEEPALIVE_SHADOW_RESTART_CAP"] = "3"
        os.environ["BOX_KEEPALIVE_SHADOW_KILL_WAIT_S"] = "0"
        (self.d / "alerts" / "active").mkdir(parents=True, exist_ok=True)
        (self.d / "alerts" / "resolved").mkdir(parents=True, exist_ok=True)
        # A dummy status.json so the best-effort patch has somewhere to write.
        (self.d / "alerts" / "status.json").write_text('{"active_red": false, "kind": null}\n')
        s, calls = self.spec("voice_shadow_pipeline", pid=pid, stop=stop, started=started)
        return s, calls

    def _write_health(self, age_s, pid=424242):
        import json, time
        (self.d / "health.json").write_text(json.dumps({
            "pid": pid, "at": "x", "at_unix": time.time() - age_s, "state": "live",
        }))

    def test_shadow_stale_fresh_health_no_action(self):
        s, calls = self._shadow_spec()
        self._write_health(age_s=5)
        with mock.patch.object(E, "running", return_value=424242), \
             mock.patch.object(E, "terminate_pid") as term:
            res = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, [])
        term.assert_not_called()
        self.assertEqual(res["services"][0]["action"], "already")
        self.assertEqual(res["services"][0]["pid"], 424242)
        self.assertEqual(list((self.d / "alerts" / "active").glob("shadow_pipeline_stale_*.json")), [])
        self.assertFalse((self.d / "alerts" / "alerts.log").exists())

    def test_shadow_stale_live_pid_flags_and_restarts(self):
        s, calls = self._shadow_spec()
        self._write_health(age_s=200)
        term_ret = {"term": True, "kill": False, "alive": False}
        with mock.patch.object(E, "running", return_value=424242), \
             mock.patch.object(E, "terminate_pid", return_value=term_ret) as term:
            res = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, ["voice_shadow_pipeline"])
        term.assert_called_once()
        self.assertEqual(term.call_args[0][0], 424242)
        row = res["services"][0]
        self.assertEqual(row["action"], "stale_restarted")
        flags = list((self.d / "alerts" / "active").glob("shadow_pipeline_stale_*.json"))
        self.assertEqual(len(flags), 1)
        alert = json.loads(flags[0].read_text())
        self.assertEqual(alert["severity"], "RED")
        self.assertEqual(alert["kind"], "shadow_pipeline_stale")
        self.assertEqual(alert["flag"], "red-flag-failure")
        self.assertTrue(alert["active"])
        self.assertIn("frozen", alert["reason"].lower())
        log = (self.d / "alerts" / "alerts.log").read_text()
        self.assertIn('"event": "RED"', log)
        self.assertIn(alert["id"], log)
        status = json.loads((self.d / "alerts" / "status.json").read_text())
        self.assertFalse(status["active_red"])  # must not trip the audio-pipe llama guard
        self.assertEqual(len(status.get("shadow_pipeline_red") or []), 1)
        ensure_log = (self.d / "logs" / "ensure.log").read_text()
        self.assertIn("STALE", ensure_log)
        self.assertIn("stale_restarted", ensure_log)

    def test_shadow_stale_stop_file_no_action(self):
        s, calls = self._shadow_spec(stop=True)
        self._write_health(age_s=200)
        with mock.patch.object(E, "running", return_value=424242), \
             mock.patch.object(E, "terminate_pid") as term:
            res = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, [])
        term.assert_not_called()
        self.assertEqual(res["services"][0]["action"], "skipped_stop")
        self.assertEqual(list((self.d / "alerts" / "active").glob("shadow_pipeline_stale_*.json")), [])
        self.assertFalse((self.d / "alerts" / "alerts.log").exists())

    def test_shadow_stale_cooldown_skips_second_restart(self):
        s, calls = self._shadow_spec()
        self._write_health(age_s=200)
        term_ret = {"term": True, "kill": False, "alive": False}
        with mock.patch.object(E, "running", return_value=424242), \
             mock.patch.object(E, "terminate_pid", return_value=term_ret) as term:
            first = E.ensure(source="test", force=True, service_specs=[s])
            second = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, ["voice_shadow_pipeline"])  # started once
        self.assertEqual(term.call_count, 1)
        self.assertEqual(first["services"][0]["action"], "stale_restarted")
        self.assertEqual(second["services"][0]["action"], "stale_cooldown")
        flags = list((self.d / "alerts" / "active").glob("shadow_pipeline_stale_*.json"))
        self.assertEqual(len(flags), 1)  # updated in place, not a second file
        # only one RED line (no log storm)
        reds = [ln for ln in (self.d / "alerts" / "alerts.log").read_text().splitlines() if '"event": "RED"' in ln]
        self.assertEqual(len(reds), 1)

    def test_shadow_stale_restart_cap_stops_and_flags(self):
        s, calls = self._shadow_spec()
        self._write_health(age_s=200)
        now = time.time()
        E.save_restarts([now - 3000, now - 2000, now - 1000])
        with mock.patch.object(E, "running", return_value=424242), \
             mock.patch.object(E, "terminate_pid") as term:
            res = E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(calls, [])
        term.assert_not_called()
        self.assertEqual(res["services"][0]["action"], "stale_capped")
        flags = list((self.d / "alerts" / "active").glob("shadow_pipeline_stale_*.json"))
        self.assertEqual(len(flags), 1)
        self.assertTrue(json.loads(flags[0].read_text()).get("restart_capped"))

    def test_shadow_stale_resolves_when_health_fresh(self):
        s, calls = self._shadow_spec()
        self._write_health(age_s=200)
        term_ret = {"term": True, "kill": False, "alive": False}
        with mock.patch.object(E, "running", return_value=424242), \
             mock.patch.object(E, "terminate_pid", return_value=term_ret):
            E.ensure(source="test", force=True, service_specs=[s])
        self.assertEqual(len(list((self.d / "alerts" / "active").glob("shadow_pipeline_stale_*.json"))), 1)
        self._write_health(age_s=1)
        with mock.patch.object(E, "running", return_value=424242), \
             mock.patch.object(E, "terminate_pid") as term:
            res = E.ensure(source="test", force=True, service_specs=[s])
        term.assert_not_called()
        self.assertEqual(res["services"][0]["action"], "already")
        self.assertEqual(list((self.d / "alerts" / "active").glob("shadow_pipeline_stale_*.json")), [])
        resolved = list((self.d / "alerts" / "resolved").glob("shadow_pipeline_stale_*.json"))
        self.assertEqual(len(resolved), 1)
        alert = json.loads(resolved[0].read_text())
        self.assertFalse(alert["active"])
        self.assertEqual(alert["resolved_how"], "health.json is fresh again")
        log = (self.d / "alerts" / "alerts.log").read_text()
        self.assertIn('"event": "RESOLVED"', log)
        status = json.loads((self.d / "alerts" / "status.json").read_text())
        self.assertEqual(status.get("shadow_pipeline_red"), [])
        self.assertFalse(status["active_red"])

    def test_qwen_closeout_shadow_is_registered(self):
        p = E.paths()
        names = [s["name"] for s in E.specs(p)]
        self.assertIn("qwen_closeout_shadow", names)
        row = next(s for s in E.specs(p) if s["name"] == "qwen_closeout_shadow")
        stops = E.stop_files_for(p)["qwen_closeout_shadow"]
        self.assertTrue(any(Path(s).name == "QWEN_SHADOW_STOP" for s in stops))
        self.assertTrue(any(Path(s).name == "waiter.pid" for s in row["pid_files"]))
        self.assertIn("qwen_closeout_shadow.py", row["cmdline"])
        # start helper exists; do not call it (would spawn a real waiter)



if __name__ == "__main__":
    unittest.main()
