import json, os, sys, tempfile, unittest, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from android_window.approval import ApprovalBook
from android_window.audit import AuditLog, AuditError
from android_window.channel import ChannelManager, BackoffPolicy
from android_window.hooks import default_registry, HookRegistry, Hook, no_args, REFUSED_CAPABILITIES
from android_window.protocol import Provenance, Request, ProtocolError
from android_window.transport import MockTransport, Endpoint, AdbTransport, TransportError
from android_window.window import Window

IRIS = Provenance("inst-a1", "iris", "home-office-pc", "iris-launcher")
TEST = Provenance("inst-t1", "test", "box", "test-harness")
SHELL = Provenance("inst-s1", "shell", "box", "shell-harness")


def _read(path):
    with open(path) as f:
        return f.read()


class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


def make(reachable=None, max_rounds=4):
    d = tempfile.mkdtemp()
    phone = MockTransport(reachable=reachable or {"usb": "device"})
    sleeps = []
    ch = ChannelManager(phone, [Endpoint("usb", "SERIAL-NEVER-LOGGED"), Endpoint("wifi", "mdns")],
                        policy=BackoffPolicy(max_rounds=max_rounds), sleep=sleeps.append, seed=7)
    clock = Clock()
    approvals = ApprovalBook(clock=clock)
    w = Window(ch, default_registry(), AuditLog(os.path.join(d, "audit.jsonl")), approvals)
    return w, phone, ch, sleeps, approvals, clock, d


class TestProtocol(unittest.TestCase):
    def test_roundtrip_and_validation(self):
        r = Request("battery", {}, TEST, session="s", seq=1)
        r2 = Request.from_json(r.to_json())
        self.assertEqual(r2.to_dict(), r.to_dict())

    def test_credentials_refused(self):
        for k in ("password", "pin", "otp", "pairing_code", "token"):
            with self.assertRaises(ProtocolError):
                Request("battery", {"nested": {k: "x"}}, TEST, session="s", seq=1).validate()

    def test_bad_fields(self):
        bad = [Request("Bad Hook", {}, TEST, "s", 1), Request("battery", {}, TEST, "s", 0),
               Request("battery", {}, TEST, "s", 1, timeout_s=999),
               Request("battery", {}, Provenance("x", "god", "box", "l"), "s", 1),
               Request("battery", {}, Provenance("x", "test", "my host!", "l"), "s", 1)]
        for r in bad:
            with self.assertRaises(ProtocolError):
                r.validate()


class TestChannel(unittest.TestCase):
    def test_usb_first(self):
        w, phone, ch, *_ = make({"usb": "device", "wifi": "device"})
        self.assertEqual(ch.open(), "open")
        self.assertEqual(ch.status.endpoint, "usb")
        self.assertEqual(phone.connects, ["usb"])

    def test_falls_back_to_wifi(self):
        w, phone, ch, *_ = make({"usb": "absent", "wifi": "device"})
        self.assertEqual(ch.open(), "open")
        self.assertEqual(ch.status.endpoint, "wifi:mdns")

    def test_drop_detected_and_reopened(self):
        w, phone, ch, *_ = make()
        ch.open(); phone.drop()
        self.assertEqual(ch.heartbeat(), "open")
        self.assertEqual(ch.status.drops, 1)
        self.assertEqual(ch.status.opened_count, 2)

    def test_backoff_grows_and_caps_then_down(self):
        w, phone, ch, sleeps, *_ = make({"usb": "absent"}, max_rounds=8)
        self.assertEqual(ch.reopen(), "down")
        self.assertEqual(len(sleeps), 7)
        self.assertTrue(all(sleeps[i] < sleeps[i + 1] for i in range(5)))
        self.assertLessEqual(max(sleeps), 60 * 1.2)

    def test_needs_person_stops_retrying(self):
        for state in ("unauthorized", "needs_pairing"):
            w, phone, ch, sleeps, *_ = make({"usb": state})
            self.assertEqual(ch.reopen(), "needs_person")
            self.assertEqual(sleeps, [])
            self.assertIn("phone", ch.status.message)

    def test_no_threads_or_timers(self):
        src = _read(os.path.join(ROOT, "android_window", "channel.py"))
        for word in ("import threading", "Timer(", "asyncio", "sched"):
            self.assertNotIn(word, src)


class TestReadHooks(unittest.TestCase):
    def setUp(self):
        self.w, self.phone, *_ = make()

    def call(self, hook, args=None, prov=TEST):
        return self.w.call(self.w.new_request(hook, args or {}, prov))

    def test_battery(self):
        r = self.call("battery")
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.result, {"percent": 81, "status": "charging", "plugged": ["USB"],
                                    "temperature_c": 31.2})

    def test_memory(self):
        r = self.call("memory")
        self.assertEqual(r.result["total_mb"], 3655)
        self.assertEqual(r.result["available_mb"], 957)
        self.assertEqual(r.result["swap_used_mb"], 766)

    def test_storage(self):
        r = self.call("storage")
        self.assertEqual(r.result["percent_used"], 72)
        self.assertAlmostEqual(r.result["free_gb"], 29.8)

    def test_foreground(self):
        self.assertEqual(self.call("foreground_app").result, {"package": "com.facebook.katana"})
        self.phone.outputs["dumpsys activity activities"] = \
            "  mResumedActivity: ActivityRecord{9 u0 com.whatsapp/.Main t3}\n"
        self.assertEqual(self.call("foreground_app").result, {"package": "com.whatsapp"})

    def test_notifications_counts_only(self):
        r = self.call("notifications_count")
        self.assertEqual(r.result["total"], 3)
        self.assertEqual(r.result["by_package"]["com.whatsapp"], 2)
        self.assertNotIn("SHOULD_NEVER", json.dumps(r.to_dict()))
        self.assertNotIn("SHOULD_NEVER", _read(self.w.audit.path))

    def test_list_packages(self):
        r = self.call("list_packages", {"scope": "third_party"})
        self.assertEqual(r.result["count"], 4)
        self.assertEqual(self.phone.calls[-1], ["pm", "list", "packages", "-3"])
        self.assertFalse(self.call("list_packages", {"scope": "; rm -rf /"}).ok)

    def test_unknown_hook_and_extra_args(self):
        self.assertEqual(self.call("screen_capture").error["code"], "unknown_hook")
        self.assertEqual(self.call("battery", {"x": 1}).error["code"], "bad_args")

    def test_read_retries_once_after_drop(self):
        self.call("battery"); self.phone.drop()
        r = self.call("memory")
        self.assertTrue(r.ok)
        self.assertEqual(self.w.channel.status.drops, 1)

    def test_channel_down_reported(self):
        self.phone.reachable = {}
        r = self.call("battery")
        self.assertEqual(r.error["code"], "channel_down")

    def test_timeout(self):
        self.phone.hang_on.add("dumpsys battery")
        self.assertEqual(self.call("battery").error["code"], "timeout")

    def test_any_class_may_read(self):
        self.assertTrue(self.call("battery", prov=SHELL).ok)


class TestMutating(unittest.TestCase):
    def setUp(self):
        self.w, self.phone, self.ch, _, self.ap, self.clock, _ = make()

    def req(self, hook="set_animation_scale", args=None, prov=IRIS):
        return self.w.new_request(hook, args if args is not None else {"scale": "0.5"}, prov)

    def test_needs_approval(self):
        r = self.w.call(self.req())
        self.assertEqual(r.error["code"], "approval_required")
        self.assertEqual(self.phone.settings, {})

    def test_approved_once(self):
        q = self.req()
        q.approval = self.ap.grant(q.id, q.hook, q.args, "drayden")
        r = self.w.call(q)
        self.assertTrue(r.ok, r.error)
        self.assertEqual(set(self.phone.settings.values()), {"0.5"})
        # replay with the same approval on a new request is refused
        q2 = self.req(); q2.approval = q.approval
        self.assertEqual(self.w.call(q2).error["code"], "approval_invalid")

    def test_approval_bound_to_args_and_expires(self):
        q = self.req(args={"scale": "0"})
        q.approval = self.ap.grant(q.id, q.hook, {"scale": "0.5"}, "drayden")
        self.assertEqual(self.w.call(q).error["code"], "approval_invalid")
        q = self.req()
        q.approval = self.ap.grant(q.id, q.hook, q.args, "drayden")
        self.clock.t += 301
        self.assertEqual(self.w.call(q).error["code"], "approval_invalid")

    def test_only_drayden_approves_only_iris_mutates(self):
        with self.assertRaises(PermissionError):
            self.ap.grant("x" * 16, "force_stop_app", {}, "someone")
        for prov in (TEST, SHELL, Provenance("inst-z", "seeded", "box", "seeding-script")):
            q = self.req(prov=prov)
            q.approval = self.ap.grant(q.id, q.hook, q.args, "drayden")
            self.assertEqual(self.w.call(q).error["code"], "not_permitted")

    def test_force_stop_validation(self):
        for bad in ("com.android.systemui", "a; reboot", "x"):
            q = self.req("force_stop_app", {"package": bad})
            self.assertEqual(self.w.call(q).error["code"], "bad_args")

    def test_mutate_not_resent_after_drop(self):
        self.w.call(self.w.new_request("battery", {}, TEST))
        self.phone.drop()
        q = self.req("force_stop_app", {"package": "com.whatsapp"})
        q.approval = self.ap.grant(q.id, q.hook, q.args, "drayden")
        # the channel's last check is still fresh, so the drop surfaces mid-call
        r = self.w.call(q)
        self.assertEqual(r.error["code"], "channel_down")
        sent = [c for c in self.phone.calls if c[:2] == ["am", "force-stop"]]
        self.assertEqual(len(sent), 1)

    def test_registry_rules(self):
        r = HookRegistry()
        with self.assertRaises(ValueError):
            r.register(Hook("screen_capture", "read", "", no_args, lambda a: [], lambda o, a: 0))
        with self.assertRaises(ValueError):
            r.register(Hook("wipe", "mutate", "", no_args, lambda a: [], lambda o, a: 0))
        self.assertIn("microphone", REFUSED_CAPABILITIES)
        self.assertEqual(default_registry().names("mutate"),
                         ["force_stop_app", "set_animation_scale"])


class TestAuditAndSession(unittest.TestCase):
    def test_every_call_audited_and_chain_verifies(self):
        w, phone, *_ = make()
        w.call(w.new_request("battery", {}, TEST))
        w.call(w.new_request("set_animation_scale", {"scale": "0.5"}, IRIS))
        lines = w.audit.read()
        calls = [l for l in lines if l["kind"] == "hook_call"]
        self.assertEqual([c["data"]["ok"] for c in calls], [True, False])
        self.assertTrue(any(l["kind"] == "channel_open" for l in lines))
        self.assertEqual(w.audit.verify(), (True, ""))
        self.assertNotIn("SERIAL-NEVER-LOGGED", _read(w.audit.path))

    def test_tamper_detected(self):
        w, *_ , d = make()
        w.call(w.new_request("battery", {}, TEST))
        text = _read(w.audit.path).replace('"ok": true', '"ok": false')
        with open(w.audit.path, "w") as f:
            f.write(text)
        self.assertFalse(w.audit.verify()[0])
        with self.assertRaises(AuditError):
            AuditLog(w.audit.path)

    def test_no_backdating(self):
        d = tempfile.mkdtemp()
        times = iter(["2026-11-18T12:00:00", "2026-11-18T11:00:00"])
        log = AuditLog(os.path.join(d, "a.jsonl"), now=lambda: next(times))
        log.append("x", {})
        with self.assertRaises(AuditError):
            log.append("x", {})

    def test_audit_refuses_credentials(self):
        d = tempfile.mkdtemp()
        with self.assertRaises(ProtocolError):
            AuditLog(os.path.join(d, "a.jsonl")).append("x", {"password": "p"})

    def test_seq_replay_refused(self):
        w, *_ = make()
        q = w.new_request("battery", {}, TEST)
        self.assertTrue(w.call(q).ok)
        self.assertEqual(w.call(q).error["code"], "bad_envelope")

    def test_session_moves_to_another_host(self):
        w, *_ = make()
        w.call(w.new_request("battery", {}, TEST))
        blob = w.export_session()
        w2, phone2, ch2, *_ = make()
        w2b = Window.resume(blob, ch2, default_registry(), w2.audit)
        self.assertEqual(w2b.session["device"], w.session["device"])
        self.assertEqual(w2b.session["next_seq"], 2)
        self.assertIn("battery", w2b.session["last"])
        boxp = Provenance("inst-b1", "test", "box", "test-harness")
        self.assertTrue(w2b.call(w2b.new_request("memory", {}, boxp)).ok)
        self.assertNotIn("SERIAL", blob)

    def test_device_key_random(self):
        a, *_ = make(); b, *_ = make()
        self.assertRegex(a.session["device"], r"^dev-[0-9a-f]{12}$")
        self.assertNotEqual(a.session["device"], b.session["device"])

    def test_on_open_plug_point_empty(self):
        w, *_ = make()
        self.assertEqual(w.on_open, [])
        seen = []
        w.on_open.append(lambda win: seen.append(win.session["device"]))
        w.call(w.new_request("battery", {}, TEST))
        self.assertEqual(len(seen), 1)


class FakeRunner:
    def __init__(self, script): self.script, self.calls = script, []
    def __call__(self, argv, **kw):
        self.calls.append(argv)
        key = " ".join(argv[1:])
        for pat, (rc, out, err) in self.script.items():
            if key.startswith(pat):
                return subprocess.CompletedProcess(argv, rc, out, err)
        return subprocess.CompletedProcess(argv, 1, "", "unknown")


class TestAdbTransportOffline(unittest.TestCase):
    """AdbTransport with a fake runner. adb itself is never started."""

    def test_usb_connect_and_shell_quoting(self):
        fr = FakeRunner({"devices": (0, "List of devices attached\nR58X device\n", ""),
                         "-s R58X shell": (0, "__pw_ok__\n", "")})
        t = AdbTransport(adb_path="adb", runner=fr)
        self.assertEqual(t.connect(Endpoint("usb", "R58X")), "device")
        self.assertEqual(t.shell(["echo", "__pw_ok__"], 5)[1], "__pw_ok__\n")
        self.assertEqual(fr.calls[-1], ["adb", "-s", "R58X", "shell", "echo __pw_ok__"])
        with self.assertRaises(ValueError):
            t.shell(["echo", "$(reboot)"], 5)

    def test_unauthorized_and_wifi_mdns(self):
        fr = FakeRunner({"devices": (0, "List of devices attached\nR58X unauthorized\n"
                                        "192.168.1.20:41235 device\n", ""),
                         "mdns services": (0, "adb-R58X-abc\t_adb-tls-connect._tcp\t"
                                              "192.168.1.20:41235\n", ""),
                         "connect 192.168.1.20:41235": (0, "connected to 192.168.1.20:41235\n", "")})
        t = AdbTransport(runner=fr)
        self.assertEqual(t.connect(Endpoint("usb", "R58X")), "unauthorized")
        self.assertEqual(t.connect(Endpoint("wifi", "mdns")), "device")
        self.assertEqual(t.serial, "192.168.1.20:41235")

    def test_needs_pairing_and_lost(self):
        fr = FakeRunner({"connect": (1, "", "failed to authenticate to 10.0.0.5:5555")})
        t = AdbTransport(runner=fr)
        self.assertEqual(t.connect(Endpoint("wifi", "10.0.0.5:5555")), "needs_pairing")
        fr2 = FakeRunner({"-s": (1, "", "error: device offline")})
        t2 = AdbTransport(runner=fr2); t2.serial = "X"
        with self.assertRaises(TransportError):
            t2.shell(["echo", "hi"], 5)
        self.assertIsNone(t2.serial)


class TestHouseRules(unittest.TestCase):
    def test_no_iris_claiming_instances_and_no_live_paths(self):
        for dp, _, fs in os.walk(ROOT):
            if "__pycache__" in dp or "examples" in dp or "test-results" in dp:
                continue
            for f in fs:
                self.assertNotRegex(f.lower(), r"iris")
                if f.endswith(".py") and f != "test_window.py":
                    src = _read(os.path.join(dp, f))
                    for bad in ("HOT_START", "BEHAVIORAL_LAYER", "voice-agent", "IrisCall",
                                "XAI_API_KEY", "OneDrive", "C:\\\\Users"):
                        self.assertNotIn(bad, src, f"{f} references {bad}")
                    for imp in ("import pyaudio", "sounddevice", "import wave"):
                        self.assertNotIn(imp, src)

if __name__ == "__main__":
    unittest.main()
