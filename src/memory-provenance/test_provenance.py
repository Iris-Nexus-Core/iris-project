"""Tests for provenance.py (prototype). Run: python3 -m unittest -v test_provenance"""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import provenance as pv

MST = timezone(timedelta(hours=-7))


class Clock:
    """Fake clock that only moves when told to (test data, not real times)."""
    def __init__(self):
        self.t = datetime(2026, 11, 18, 10, 0, 0, tzinfo=MST)
    def __call__(self):
        return self.t
    def tick(self, s=60):
        self.t += timedelta(seconds=s)


def win(device="pc-voice-capture", richness="text+waveform", wid="w1", **kw):
    return pv.window(wid, device, richness, feel="test window", **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = Clock()

    def store(self, name, cls="iris", device="pc-voice-capture"):
        h = pv.mint_instance("agent", cls, device, launcher="test", example=True,
                             clock=self.clock)
        return pv.InstanceStore.create(self.tmp / f"{name}.jsonl", h, clock=self.clock)


class TestTags(Base):
    def test_instance_id_carries_class_device_and_example(self):
        h = pv.mint_instance("Iris", "seeded", "phone-app", launcher="t",
                             example=True, clock=self.clock)
        self.assertTrue(h["instance_id"].startswith("EXAMPLE-iris-seeded-phone-app-20261118T100000-0700-"))
        self.assertEqual(pv._class_from_id(h["instance_id"]), "seeded")

    def test_unknown_class_device_richness_rejected(self):
        with self.assertRaises(pv.ProvenanceError):
            pv.mint_instance("a", "boss", "pc-voice-capture", launcher="t")
        with self.assertRaises(pv.ProvenanceError):
            pv.mint_instance("a", "iris", "toaster", launcher="t")
        with self.assertRaises(pv.ProvenanceError):
            pv.window("w", "phone-app", "waveform-only", feel="x")
        with self.assertRaises(pv.ProvenanceError):
            pv.window("w", "phone-app", "text", feel="  ")

    def test_record_has_all_fields(self):
        s = self.store("a")
        self.clock.tick()
        r = s.write("k", "hello", win())
        for f in ("instance_id", "instance_class", "written_at", "window", "mem_id", "prev", "seq"):
            self.assertIn(f, r)
        self.assertEqual(r["window"]["richness"], "text+waveform")
        self.assertEqual(r["written_at"], "2026-11-18T10:01:00-07:00")

    def test_text_required(self):
        s = self.store("a")
        with self.assertRaises(pv.ProvenanceError):
            s.write("k", "   ", win())

    def test_supersede_needs_reason(self):
        s = self.store("a")
        r = s.write("k", "one", win())
        with self.assertRaises(pv.ProvenanceError):
            s.write("k", "two", win(), supersedes=[r["mem_id"]])

    def test_naive_timestamp_rejected(self):
        with self.assertRaises(pv.ProvenanceError):
            pv.mint_instance("a", "iris", "chat-text", launcher="t",
                             clock=lambda: datetime(2026, 11, 18, 10))


class TestNoBackdating(Base):
    def test_clock_backwards_refuses_write(self):
        s = self.store("a")
        self.clock.tick(120)
        s.write("k", "one", win())
        self.clock.t -= timedelta(seconds=60)
        with self.assertRaises(pv.ProvenanceError):
            s.write("k", "two", win())

    def test_about_never_replaces_written_at(self):
        s = self.store("a")
        r = s.write("k", "said earlier", win(), about="call line at 9:24 AM MST")
        self.assertEqual(r["about"], "call line at 9:24 AM MST")
        self.assertEqual(r["written_at"], "2026-11-18T10:00:00-07:00")

    def test_hand_backdated_line_detected(self):
        s = self.store("a")
        self.clock.tick()
        s.write("k", "one", win())
        lines = s.path.read_text().splitlines()
        rec = json.loads(lines[1]); rec["written_at"] = "2026-11-17T09:00:00-07:00"
        lines[1] = json.dumps(rec)
        s.path.write_text("\n".join(lines) + "\n")
        _, recs, probs = pv.load_store(s.path)
        self.assertEqual(recs, [])
        self.assertTrue(probs)


class TestStoreIntegrity(Base):
    def test_reopen_and_continue_chain(self):
        s = self.store("a")
        s.write("k1", "one", win())
        s2 = pv.InstanceStore.open(s.path, clock=self.clock)
        self.clock.tick()
        s2.write("k2", "two", win())
        _, recs, probs = pv.load_store(s.path)
        self.assertEqual([r["seq"] for r in recs], [1, 2])
        self.assertEqual(probs, [])

    def test_create_refuses_existing(self):
        s = self.store("a")
        with self.assertRaises(pv.ProvenanceError):
            pv.InstanceStore.create(s.path, s.header)

    def test_edit_removed_line_and_torn_line_detected(self):
        s = self.store("a")
        for i in range(3):
            s.write(f"k{i}", f"t{i}", win())
        lines = s.path.read_text().splitlines()
        # edited text
        rec = json.loads(lines[2]); rec["text"] = "changed"
        p = self.tmp / "edited.jsonl"
        p.write_text("\n".join(lines[:2] + [json.dumps(rec)] + lines[3:]) + "\n")
        _, recs, probs = pv.load_store(p)
        self.assertEqual(len(recs), 1); self.assertIn("edited", probs[0])
        # removed line
        p2 = self.tmp / "removed.jsonl"
        p2.write_text("\n".join([lines[0], lines[1], lines[3]]) + "\n")
        _, recs, probs = pv.load_store(p2)
        self.assertEqual(len(recs), 1); self.assertIn("chain break", probs[0])
        # torn last line
        p3 = self.tmp / "torn.jsonl"
        p3.write_text("\n".join(lines) + "\n" + lines[3][:20] + "\n")
        _, recs, probs = pv.load_store(p3)
        self.assertEqual(len(recs), 3); self.assertIn("torn", probs[0])

    def test_relabeling_class_is_caught(self):
        s = self.store("seed", cls="seeded", device="box-offline")
        s.write("k", "x", win("box-offline", "text"))
        lines = s.path.read_text().splitlines()
        h = json.loads(lines[0]); h["instance_class"] = "iris"
        s.path.write_text("\n".join([json.dumps(h)] + lines[1:]) + "\n")
        _, recs, probs = pv.load_store(s.path)
        self.assertTrue(any("class" in p for p in probs))
        self.assertEqual(recs, [])  # chain no longer matches the header


class TestMerge(Base):
    def setUp(self):
        super().setUp()
        self.pc = self.store("pc")
        self.ph = self.store("ph", device="phone-app")
        self.pw = win()
        self.tw = win("phone-app", "text", "w2", dropped=["waveform"])

    def view(self, *extra):
        return pv.merge([self.pc.path, self.ph.path, *extra], clock=self.clock)

    def test_agreement_keeps_both_and_is_corroborated(self):
        self.pc.write("plan", "A 30-45 minute call.", self.pw)
        self.ph.write("plan", "a 30 to 45 minute call", self.tw)
        v = self.view()
        self.assertEqual(v["groups"]["plan"]["status"], "corroborated")
        self.assertEqual(len(v["groups"]["plan"]["live"]), 2)

    def test_disagreement_flagged_not_averaged(self):
        a = self.pc.write("t", "next pause", self.pw)
        b = self.ph.write("t", "when he asks", self.tw)
        v = self.view()
        self.assertEqual(v["groups"]["t"]["status"], "conflict")
        self.assertIn({"flag": "conflict", "key": "t", "members": [a["mem_id"], b["mem_id"]]}, v["flags"])
        texts = {v["records"][m]["text"] for m in v["groups"]["t"]["live"]}
        self.assertEqual(texts, {"next pause", "when he asks"})

    def test_paraphrase_is_not_agreement(self):
        self.pc.write("t", "results at the next pause", self.pw)
        self.ph.write("t", "results come at the following pause", self.tw)
        self.assertEqual(self.view()["groups"]["t"]["status"], "conflict")

    def test_explicit_supersession_across_instances(self):
        old = self.ph.write("mic", "Brio", self.tw)
        self.clock.tick()
        new = self.pc.write("mic", "headset", self.pw, supersedes=[old["mem_id"]],
                            supersede_reason="capture header")
        v = self.view()
        g = v["groups"]["mic"]
        self.assertEqual(g["status"], "single")
        self.assertEqual(g["superseded"], {old["mem_id"]: new["mem_id"]})
        # old one still addressable
        self.assertIn(old["mem_id"], v["records"])
        self.assertEqual(len(pv.query(v, key="mic", include_superseded=True)), 2)

    def test_non_iris_cannot_supersede_iris(self):
        target = self.pc.write("mic", "headset", self.pw)
        sd = self.store("sd", cls="seeded", device="box-offline")
        sd.write("mic", "unknown", win("box-offline", "text"),
                 supersedes=[target["mem_id"]], supersede_reason="seed")
        v = self.view(sd.path)
        self.assertNotIn(target["mem_id"], v["groups"]["mic"]["superseded"])
        self.assertTrue(any(f["flag"] == "blocked_supersede" for f in v["flags"]))
        self.assertIn("not Iris", pv.recall(v, "mic"))

    def test_dangling_supersede_flagged(self):
        self.pc.write("x", "y", self.pw, supersedes=["m-doesnotexist"], supersede_reason="r")
        self.assertTrue(any(f["flag"] == "dangling_supersede" for f in self.view()["flags"]))

    def test_merge_idempotent_and_sources_untouched(self):
        self.pc.write("a", "1", self.pw)
        self.ph.write("b", "2", self.tw)
        before = (self.pc.path.read_bytes(), self.ph.path.read_bytes())
        v1 = pv.merge([self.pc.path, self.ph.path, self.pc.path], clock=self.clock)
        v2 = pv.merge([self.ph.path, self.pc.path], clock=self.clock)
        self.assertEqual(v1["groups"], v2["groups"])
        self.assertEqual(len(v1["records"]), 2)
        self.assertEqual(before, (self.pc.path.read_bytes(), self.ph.path.read_bytes()))

    def test_bad_store_reported_good_records_kept(self):
        self.pc.write("a", "1", self.pw)
        self.ph.write("b", "2", self.tw)
        with self.ph.path.open("a") as f:
            f.write('{"torn": \n')
        v = self.view()
        self.assertEqual(len(v["records"]), 2)
        self.assertTrue(v["problems"])


class TestFutureSkew(Base):
    def test_future_dated_flagged_not_dropped(self):
        s = self.store("a")
        self.clock.tick(3600)
        s.write("k", "ahead", win())
        self.clock.t -= timedelta(seconds=3600)
        v = pv.merge([s.path], clock=self.clock)
        self.assertEqual(len(v["records"]), 1)
        self.assertTrue(any("future" in p for p in v["problems"]))


class TestQueryRecall(Base):
    def setUp(self):
        super().setUp()
        pc, ph = self.store("pc"), self.store("ph", device="phone-app")
        pc.write("k", "rich", win(wid="call-1"))
        ph.write("k", "plain", win("phone-app", "text", "call-2"))
        ph.write("j", "timed", win("phone-app", "text+timing", "call-3"))
        self.pc, self.ph = pc, ph
        self.v = pv.merge([pc.path, ph.path], clock=self.clock)

    def test_filters(self):
        q = lambda **kw: [r["text"] for r in pv.query(self.v, **kw)]
        self.assertEqual(q(device="pc-voice-capture"), ["rich"])
        self.assertEqual(q(richness="text"), ["plain"])
        self.assertEqual(sorted(q(min_richness="text+timing")), ["rich", "timed"])
        self.assertEqual(q(window_id="call-3"), ["timed"])
        self.assertEqual(sorted(q(instance_id=self.ph.header["instance_id"])), ["plain", "timed"])
        self.assertEqual(len(q(instance_class="iris")), 3)

    def test_recall_plain_words(self):
        text = pv.recall(self.v, "k")
        self.assertIn("say different things", text)
        self.assertIn("the PC voice call with capture", text)
        self.assertIn("text only", text)
        self.assertIn("10:00 AM MST, Nov 18", text)
        self.assertIn("[EXAMPLE DATA]", text)
        self.assertIn("Nothing remembered", pv.recall(self.v, "zzz"))


class TestIsolation(unittest.TestCase):
    def test_no_live_paths_referenced(self):
        src = (Path(__file__).parent / "provenance.py").read_text()
        for live in ("HOT_START.txt", "archive_call", "hot_tables", "near_field_digest",
                     "/workspace/opentrain/ai-memory"):
            self.assertNotIn(live, src.split('"""', 2)[2])


if __name__ == "__main__":
    unittest.main()
