import json, re, shutil, tempfile, unittest
from pathlib import Path
from helpers import ROOT, make_agent
from base_agent.config import load_config
from base_agent.errors import IdentityViolation
from base_agent.identity_guard import FORBIDDEN_IDENTITY_TERMS
from base_agent.slots import load_slot, ship_check
from base_agent.tools import registry


class TestNeverProtectedPersona(unittest.TestCase):
    def test_runtime_files_never_name_a_protected_persona(self):
        # README.md carries the owner/preparer attribution line and is excluded;
        # identity_guard.py holds the forbidden list itself.
        skip = {"identity_guard.py", "test_identity_privacy_slots.py"}
        dirs = ["base_agent", "config", "slots", "profiles"]
        for d in dirs:
            for f in (ROOT / d).rglob("*"):
                if f.is_file() and f.name not in skip and f.suffix in {".py", ".json", ".md", ".txt"}:
                    text = f.read_text(encoding="utf-8").lower()
                    for term in FORBIDDEN_IDENTITY_TERMS:
                        self.assertIsNone(re.search(rf"\b{term}\b", text), f"{f} names {term}")

    def test_agent_refuses_protected_name(self):
        cfg = load_config(overrides={"agent": {"display_name": "Iris"}})
        from base_agent.loop import Agent
        with self.assertRaises(IdentityViolation):
            Agent(cfg, log_dir=tempfile.mkdtemp())

    def test_identity_slot_refuses_protected_persona(self):
        tmp = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / "slots", tmp / "slots")
        (tmp / "slots" / "identity" / "who.md").write_text("You are Iris.")
        with self.assertRaises(IdentityViolation):
            load_slot("identity", tmp)


class TestSlotsAndManifest(unittest.TestCase):
    def test_slots_exist_and_are_empty(self):
        for s in ("values", "ethics_covenant", "identity"):
            self.assertTrue((ROOT / "slots" / s / "README.md").exists())
            self.assertEqual(load_slot(s), "")

    def test_not_shippable_until_manifest_filled(self):
        blockers = ship_check()
        self.assertTrue(any("values" in b for b in blockers))
        self.assertTrue(any(b.startswith("D6") for b in blockers))


class TestDeviceProfilePrivacy(unittest.TestCase):
    def test_no_identifiers_in_profiles(self):
        patterns = {
            "imei/serial-like 14-17 digits": r"\b\d{14,17}\b",
            "mac": r"\b[0-9a-f]{2}(:[0-9a-f]{2}){5}\b",
            "ipv4": r"\b\d{1,3}(\.\d{1,3}){3}\b",
            "phone": r"\+\d[\d \-]{8,}",
        }
        for f in (ROOT / "profiles").glob("*"):
            text = f.read_text().lower()
            for name, pat in patterns.items():
                self.assertIsNone(re.search(pat, text), f"{f.name}: {name}")
        prof = json.loads((ROOT / "profiles" / "pilot_galaxy_a52s.json").read_text())
        for key in ("serial", "imei", "phone_number", "mac", "ip"):
            self.assertNotIn(key, prof["device"])
        self.assertFalse(prof["agent_constraints"]["grok_installed"])


class TestPilotTools(unittest.TestCase):
    def test_all_four_stubs_present_and_inert(self):
        reg = registry()
        self.assertEqual(set(reg), {"trades_language", "appointment_setting",
                                    "opportunity_crawl", "youtube_backbone"})
        for name, t in reg.items():
            payload = {"stage": "title"} if name == "youtube_backbone" else {"text": "x"}
            self.assertEqual(t.run(payload).status, "stub")
        self.assertEqual(reg["youtube_backbone"].run({"stage": "nope"}).status, "error")


if __name__ == "__main__":
    unittest.main()
