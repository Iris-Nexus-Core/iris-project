import ast, unittest
from pathlib import Path
from helpers import ROOT
from base_agent.audio_upload import AudioUploadHook, NullTransport
from base_agent.config import load_config
from base_agent.datapath import ClipRef, Turn
from base_agent.errors import ConsentRequired, ProtectedInvariantError

CLIP = ClipRef("clips/t1.wav", 2.0, 4.5)


class TestDataPath(unittest.TestCase):
    def test_live_payload_is_text_plus_clip_ref_only(self):
        p = Turn("t1", "user", "hello", CLIP).live_payload()
        self.assertEqual(set(p), {"turn_id", "speaker", "text", "clip_ref"})
        self.assertEqual(p["clip_ref"]["start_s"], 2.0)

    def test_clip_ref_must_be_local(self):
        with self.assertRaises(ValueError):
            ClipRef("https://example.com/a.wav", 0, 1)

    def test_post_annotations_attach_later(self):
        t = Turn("t1", "user", "hi", CLIP)
        t.attach_post_annotations("server_tone_v0", {"tempo": "fast"})
        self.assertNotIn("post_annotations", t.live_payload())


class TestAudioUpload(unittest.TestCase):
    def test_disabled_by_default(self):
        h = AudioUploadHook(load_config())
        self.assertFalse(h.check().allowed)
        with self.assertRaises(ConsentRequired):
            h.submit(CLIP)

    def test_enabled_without_consent_refused_by_config(self):
        with self.assertRaises(ProtectedInvariantError):
            load_config(overrides={"audio_upload": {"enabled": True}})

    def test_consent_without_endpoint_refused(self):
        cfg = load_config(overrides={"audio_upload": {"enabled": True, "consent_given": True}})
        with self.assertRaises(ConsentRequired):
            AudioUploadHook(cfg).submit(CLIP)

    def test_full_config_uses_stub_transport_and_sends_nothing(self):
        cfg = load_config(overrides={"audio_upload": {"enabled": True, "consent_given": True,
                                                      "endpoint": "stub://post-processing"}})
        t = NullTransport()
        r = AudioUploadHook(cfg, t).submit(CLIP)
        self.assertFalse(r["sent"])

    def test_no_network_or_audio_analysis_imports_in_package(self):
        banned = {"urllib", "http", "socket", "requests", "ssl", "ftplib", "smtplib",
                  "wave", "audioop", "numpy", "librosa", "subprocess"}
        for py in (ROOT / "base_agent").rglob("*.py"):
            tree = ast.parse(py.read_text())
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    names = [node.module.split(".")[0]]
                for n in names:
                    self.assertNotIn(n, banned, f"{py.name} imports {n}")


if __name__ == "__main__":
    unittest.main()
