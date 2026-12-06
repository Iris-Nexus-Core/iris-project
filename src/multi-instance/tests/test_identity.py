"""Item 8: identity from voice and conversation, no prior toward any person,
no voiceprints stored. Item 7: device is never evidence of who."""
import json

from common import Base, ROOT
import identity as idn


class TestIdentity(Base):
    def test_no_evidence_means_unplaced_even_on_a_usual_device(self):
        r = idn.IdentityResolver()
        r.turn("t1", diarized_label="A")
        out = r.resolve("t1")
        self.assertEqual(out["status"], "unresolved")
        self.assertIsNone(out["name"])
        self.assertEqual(out["say"], "someone I haven't placed yet")

    def test_no_roster_no_default_no_bias(self):
        # Same evidence, names swapped -> mirror-image results.
        def run(n1, n2):
            r = idn.IdentityResolver()
            r.turn("t1", diarized_label="A"); r.turn("t2", diarized_label="B")
            r.observe("t1", "self_identification", n1, f"it's {n1}")
            r.observe("t2", "self_identification", n2, f"this is {n2}")
            return r.resolve("t1")["name"], r.resolve("t2")["name"]
        self.assertEqual(run("drayden", "sam"), ("drayden", "sam"))
        self.assertEqual(run("sam", "drayden"), ("sam", "drayden"))
        src = (ROOT / "identity.py").read_text().split('"""', 2)[2].lower()
        for name in ("drayden", "pilot", "rex"):
            self.assertNotIn(name, src)

    def test_device_and_account_refused_as_evidence(self):
        r = idn.IdentityResolver()
        r.turn("t1")
        for ev in ("device", "device_key", "account", "location", "launcher", "phone_owner"):
            with self.assertRaises(idn.EvidenceError):
                r.observe("t1", ev, "drayden", "it's his phone")

    def test_one_weak_cue_is_not_enough_and_ties_stay_open(self):
        r = idn.IdentityResolver()
        r.turn("t1", diarized_label="A")
        r.observe("t1", "shared_context", "sam", "like we said about the fence")
        self.assertEqual(r.resolve("t1")["status"], "unresolved")
        r.observe("t1", "self_identification", "alex", "it's Alex")
        r.observe("t1", "addressed_and_accepted", "sam", "Sam? yes")
        self.assertEqual(r.resolve("t1")["status"], "unresolved")   # 2.0 vs 2.5: margin too small

    def test_evidence_must_quote_what_was_said(self):
        r = idn.IdentityResolver()
        r.turn("t1")
        with self.assertRaises(idn.EvidenceError):
            r.observe("t1", "self_identification", "sam", "  ")

    def test_voice_needs_consent_and_is_never_stored(self):
        r = idn.IdentityResolver(voice_consent=False)
        r.turn("t1", voice_features=[0.1, 0.9, 0.3])
        self.assertEqual(r._features, {})                  # no consent: dropped at once
        r = idn.IdentityResolver(voice_consent=True)
        a = r.turn("t1", voice_features=[0.1, 0.9, 0.3])
        b = r.turn("t2", voice_features=[0.11, 0.88, 0.31])  # same voice, a moment later
        c = r.turn("t3", voice_features=[0.9, 0.1, 0.0])     # a different voice
        self.assertEqual(a, b); self.assertNotEqual(a, c)
        r.observe("t1", "self_identification", "sam", "it's Sam")
        r.observe("t2", "addressed_and_accepted", "sam", "yes, Sam here")
        self.assertEqual(r.resolve("t2")["name"], "sam")
        state = json.dumps(r.persisted_state())
        self.assertNotIn("0.88", state); self.assertNotIn("0.9", state)
        self.assertIn('"voice_features_stored": false', state)
        r.end_session()
        self.assertEqual(r._features, {})

    def test_module_writes_nothing(self):
        src = (ROOT / "identity.py").read_text().split('"""', 2)[2]
        for bad in ("open(", "write_text", "write_bytes", "pickle", "sqlite"):
            self.assertNotIn(bad, src)

    def test_continuation_by_topic_not_person(self):
        threads = {"iid-pc": "multi instance merge design provenance tags hold brake",
                   "iid-phone": "grocery list costco eggs milk weekend"}
        out = idn.resolve_continuation(["so about the merge brake and the provenance tags"], threads)
        self.assertEqual(out["continues"], "iid-pc")
        out = idn.resolve_continuation(["hello there"], threads)
        self.assertIsNone(out["continues"])
