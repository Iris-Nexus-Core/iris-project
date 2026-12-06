"""Item 6: hardware analysis on first contact, permission prompts as the ceiling.
Item 7: device tags say where Iris was, never who she was with."""
from common import Base, ROOT, pv
import device_probe as dp

FULL_HW = {"has_microphone": True, "has_camera": True, "has_speaker": True,
           "has_storage": True, "has_notifications": True, "cpu_count": 4}


class Spy(dp.SimulatedPermissions):
    pass


class TestProbe(Base):
    def reg(self):
        return dp.DeviceRegistry(self.tmp / "devices.jsonl", clock=self.clock,
                                 refuse_names=("Drayden", "Pilot"))

    def test_all_granted_reaches_maximum(self):
        perms = Spy({p: "granted" for p in ("microphone", "speech_recognition", "camera",
                                             "storage", "notifications")})
        prof = dp.probe("pc-voice-capture", "home office", FULL_HW, perms)
        self.assertEqual(prof["richness_ceiling"], "text+waveform")
        self.assertEqual(prof["prompts_shown"], [])
        self.assertTrue(all(c["state"] == "available" for c in prof["capabilities"].values()))

    def test_not_asked_is_prompted_exactly_once_and_answer_stands(self):
        perms = Spy({p: "not_asked" for p in ("microphone", "speech_recognition", "camera",
                                               "storage", "notifications")},
                    answers={"microphone": "granted", "speech_recognition": "granted"})
        prof = dp.probe("phone-app", "kitchen", FULL_HW, perms)
        reqs = [p for k, p in perms.calls if k == "request"]
        self.assertEqual(sorted(reqs), sorted(set(reqs)))          # once each, never twice
        self.assertEqual(prof["capabilities"]["camera"]["state"], "blocked_by_permission")
        self.assertEqual(prof["richness_ceiling"], "text+waveform")

    def test_denied_is_never_reprompted_or_routed_around(self):
        perms = Spy({"microphone": "denied", "speech_recognition": "not_asked",
                     "camera": "granted", "storage": "granted", "notifications": "restricted"})
        prof = dp.probe("phone-app", "car", FULL_HW, perms)
        self.assertNotIn(("request", "microphone"), perms.calls)
        self.assertNotIn(("request", "notifications"), perms.calls)  # restricted: not asked
        caps = prof["capabilities"]
        # everything that would need the mic is off too; no fallback route to audio
        for c in ("speech_to_text", "turn_timing", "waveform_features"):
            self.assertEqual(caps[c]["state"], "unavailable", c)
        self.assertNotIn(("request", "speech_recognition"), perms.calls)
        self.assertEqual(prof["richness_ceiling"], "text")          # text is still the floor
        self.assertEqual(caps["typed_text"]["state"], "available")

    def test_probe_only_uses_status_and_request(self):
        src = (ROOT / "device_probe.py").read_text().split('"""', 2)[2]
        for bad in ("subprocess", "ctypes", "sudo", "os.system", "socket", "gethostname",
                    "uuid", "ioreg", "system_profiler"):
            self.assertNotIn(bad, src.replace('"uuid"', "").replace("_uuid", ""), bad)

    def test_profile_recorded_once_per_new_device(self):
        reg = self.reg()
        key = dp.new_device_key()
        p1 = Spy({"microphone": "not_asked"}, answers={"microphone": "granted"})
        prof, new = reg.first_contact(key, "android-app", "living room", {"has_microphone": True,
                                                                           "cpu_count": 2}, p1)
        self.assertTrue(new)
        p2 = Spy({"microphone": "not_asked"})
        prof2, new2 = reg.first_contact(key, "android-app", "living room", {}, p2)
        self.assertFalse(new2)
        self.assertEqual(p2.calls, [])                    # no re-probe, no second prompt
        self.assertEqual(prof2["entry_id"], prof["entry_id"])
        self.assertEqual(len(reg.log.entries()), 1)
        other, new3 = reg.first_contact(dp.new_device_key(), "ipad-app", "porch", {}, Spy({}))
        self.assertTrue(new3); self.assertEqual(len(reg.log.entries()), 2)

    def test_device_key_is_random_not_hardware(self):
        a, b = dp.new_device_key(), dp.new_device_key()
        self.assertNotEqual(a, b)
        self.assertRegex(a, r"^dev-[0-9a-f]{12}$")

    def test_box_platform_info_is_harmless(self):
        info = dp.box_platform_info()
        self.assertEqual(set(info), {"os", "os_release", "machine", "python", "cpu_count"})
        dp.probe("box-offline", "the box", info, Spy({}))     # accepted as hardware facts

    def test_ceiling_limits_launch_richness(self):
        prof = dp.probe("phone-app", "car", FULL_HW, Spy({"microphone": "denied"}))
        prof["device_key"] = "dev-x"
        with self.assertRaises(pv.ProvenanceError):
            self.iris("phone-app", "text+timing", device_profile=prof)
        self.iris("phone-app", "text", device_profile=prof, dropped=["timing", "waveform"])


class TestDeviceIsPlaceNotPerson(Base):
    def test_person_fields_refused(self):
        for k in ("owner", "user", "person", "speaker", "with", "email", "serial", "uuid", "udid"):
            with self.assertRaises(dp.DeviceTagError, msg=k):
                dp.validate_device_tag({"device_class": "phone-app", "context": "car", k: "x"})

    def test_hardware_ids_cannot_ride_in(self):
        with self.assertRaises(dp.DeviceTagError):
            dp.probe("pc-voice-capture", "office", {"serial": "C02X"}, Spy({}))
        with self.assertRaises(dp.DeviceTagError):
            dp.probe("pc-voice-capture", "office", {"hostname": "box"}, Spy({}))

    def test_context_cannot_name_or_possess_a_person(self):
        reg = dp.DeviceRegistry(self.tmp / "d.jsonl", clock=self.clock, refuse_names=("Pilot",))
        for ctx in ("Drayden's phone", "Pilot phone", "Pilot\u2019s iPad"):
            with self.assertRaises(dp.DeviceTagError, msg=ctx):
                reg.first_contact(dp.new_device_key(), "phone-app", ctx, {}, Spy({}))
        with self.assertRaises(dp.DeviceTagError):
            self.iris(context="Drayden's office")
        reg.first_contact(dp.new_device_key(), "phone-app", "garage workbench", {}, Spy({}))
