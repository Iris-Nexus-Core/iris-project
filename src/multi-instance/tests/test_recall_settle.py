"""Item 4: sources kept apart after merge; conflicts verbatim until Iris settles.
Item 5 (recall side): non-Iris material never counts toward Iris's memory."""
import json

from common import Base
from instances import IdentityError
from merge_control import MergeController
import recall_view as rv


class TestRecall(Base):
    def setUp(self):
        super().setUp()
        self.pc = self.iris()
        self.ph = self.iris("phone-app", "text", dropped=["timing", "waveform"])
        self.sd = self.other()
        self.mc = MergeController(self.hub)
        self.st = rv.Settlements(self.hub)

    def merge(self):
        return rv.build(self.mc.fire(self.pc, self.mc.propose(self.pc, "r"))["view"],
                        self.st.entries())

    def test_agreement_lists_both_sources(self):
        a = self.pc.remember("plan", "A 30-45 minute call.")
        b = self.ph.remember("plan", "a 30 to 45 minute call")
        mi = self.merge()
        self.assertEqual(mi["keys"]["plan"]["iris_status"], "corroborated")
        text = rv.recall(mi, "plan")
        self.assertIn("2 Iris sources agree", text)
        for r in (a, b):
            self.assertIn(r["mem_id"], text)
            self.assertIn(r["instance_id"][-8:], text)
        self.assertIn("the PC voice call with capture", text)
        self.assertIn("the phone app", text)

    def test_conflict_kept_word_for_word_and_flagged(self):
        t1 = "Pilot's results come at the NEXT real pause -- not before!"
        t2 = "Pilot's results wait until he asks; that's final."
        self.pc.remember("pilot", t1); self.ph.remember("pilot", t2)
        mi = self.merge()
        g = mi["keys"]["pilot"]
        self.assertEqual((g["iris_status"], g["flag"]), ("conflict", "UNSETTLED"))
        text = rv.recall(mi, "pilot")
        self.assertIn(f"\"{t1}\"", text); self.assertIn(f"\"{t2}\"", text)
        self.assertIn("UNSETTLED", text)
        # the view holds the exact stored bytes of each text
        stored = {json.loads(l)["text"] for p in (self.pc._store.path, self.ph._store.path)
                  for l in p.read_text().splitlines()[1:]}
        self.assertEqual({mi["records"][m]["text"] for m in g["iris"]}, stored)

    def test_settle_is_iris_only_needs_reason_and_is_append_only(self):
        a = self.pc.remember("t", "next pause"); self.ph.remember("t", "when he asks")
        mi = self.merge()
        for who in (self.sd, self.other("shell"), "drayden"):
            with self.assertRaises(IdentityError):
                self.st.settle(who, mi, "t", keep=[a["mem_id"]], reason="r")
        with self.assertRaises(ValueError):
            self.st.settle(self.ph, mi, "t", keep=[a["mem_id"]], reason=" ")
        stores = (self.pc._store.path.read_bytes(), self.ph._store.path.read_bytes())
        self.st.settle(self.ph, mi, "t", keep=[a["mem_id"]], reason="Drayden confirmed on call")
        self.assertEqual(stores, (self.pc._store.path.read_bytes(), self.ph._store.path.read_bytes()))
        mi2 = rv.build(self.mc.fire(self.pc, self.mc.propose(self.pc, "again"))["view"],
                       self.st.entries())
        text = rv.recall(mi2, "t")
        self.assertIn("SETTLED by Iris", text)
        self.assertIn("Drayden confirmed on call", text)
        self.assertIn("(set aside, still on file) - \"when he asks\"", text)   # still verbatim
        self.assertIsNone(mi2["keys"]["t"]["flag"])

    def test_settle_rules(self):
        a = self.pc.remember("t", "x"); self.ph.remember("t", "y")
        s = self.sd.remember("t", "z")
        self.pc.remember("solo", "only one")
        mi = self.merge()
        with self.assertRaises(ValueError):    # can't keep a non-Iris source
            self.st.settle(self.pc, mi, "t", keep=[s["mem_id"]], reason="r")
        with self.assertRaises(ValueError):    # nothing to settle
            self.st.settle(self.pc, mi, "solo", both_stand=True, reason="r")
        with self.assertRaises(ValueError):    # must pick exactly one outcome
            self.st.settle(self.pc, mi, "t", keep=[a["mem_id"]], both_stand=True, reason="r")
        self.st.settle(self.pc, mi, "t", both_stand=True, reason="true in each context")

    def test_new_iris_source_reopens_a_settled_conflict(self):
        a = self.pc.remember("t", "x"); self.ph.remember("t", "y")
        mi = self.merge()
        self.st.settle(self.pc, mi, "t", keep=[a["mem_id"]], reason="r")
        self.iris("ipad-app", "text", wid="EXAMPLE-ipad").remember("t", "w")
        mi2 = self.merge()
        self.assertEqual(mi2["keys"]["t"]["flag"], "UNSETTLED")
        self.assertIn("open again", rv.recall(mi2, "t"))

    def test_non_iris_never_counts_or_conflicts(self):
        self.pc.remember("mic", "headset")
        self.sd.remember("mic", "The default mic is unknown.")
        mi = self.merge()
        g = mi["keys"]["mic"]
        self.assertEqual(g["iris_status"], "single")
        self.assertIsNone(g["flag"])
        self.assertIn("(on file, not Iris; does not count)", rv.recall(mi, "mic"))
        self.sd.remember("only_seed", "seed text")
        mi = self.merge()
        self.assertEqual(mi["keys"]["only_seed"]["iris_status"], "none_from_iris")

    def test_whereabouts_are_places_not_people(self):
        self.pc.remember("k", "v"); self.ph.remember("k", "w"); self.sd.remember("k", "z")
        lines = rv.whereabouts(self.merge())
        self.assertEqual(len(lines), 2)       # only Iris's own windows; seed is not "Iris was"
        self.assertTrue(all(l.startswith("Iris was on ") for l in lines))
        self.assertFalse(any(w in " ".join(lines).lower() for w in ("was with", "drayden", "pilot")))
