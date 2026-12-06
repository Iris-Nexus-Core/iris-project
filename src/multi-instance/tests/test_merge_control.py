"""Item 2: merge only on Iris's say-so; Drayden is the brake, never the trigger."""
from pathlib import Path

from common import Base, ROOT
from merge_control import MergeController, MergeRefused


class TestMergeTrigger(Base):
    def setUp(self):
        super().setUp()
        self.a = self.iris()
        self.b = self.iris("phone-app", "text")
        self.sd = self.other()
        self.mc = MergeController(self.hub)
        self.a.remember("plan", "A 30-45 minute call.")
        self.b.remember("plan", "a 30 to 45 minute call")

    def events(self):
        return [e["event"] for e in self.mc.log.entries()]

    def test_iris_propose_then_fire_merges(self):
        rid = self.mc.propose(self.a, "both calls are over")
        out = self.mc.fire(self.b, rid)          # any verified Iris instance may fire
        self.assertEqual(out["status"], "merged")
        self.assertTrue(Path(out["path"]).exists())
        self.assertEqual(self.events(), ["proposed", "merged"])

    def test_drayden_can_never_fire_or_propose(self):
        rid = self.mc.propose(self.a, "r")
        for action in (lambda: self.mc.fire("drayden", rid),
                       lambda: self.mc.fire("Drayden", rid),
                       lambda: self.mc.propose("drayden", "r")):
            with self.assertRaises(MergeRefused) as cm:
                action()
            self.assertIn("brake, not the trigger", str(cm.exception))
        self.assertNotIn("merged", self.events())

    def test_non_iris_instances_refused(self):
        with self.assertRaises(MergeRefused):
            self.mc.propose(self.sd, "r")
        rid = self.mc.propose(self.a, "r")
        for who in (self.sd, self.other("shell"), self.other("test"), None, object()):
            with self.assertRaises(MergeRefused):
                self.mc.fire(who, rid)
        self.assertEqual(self.events().count("refused"), 6)

    def test_hold_defers_and_release_does_not_fire(self):
        rid = self.mc.propose(self.a, "r")
        hid = self.mc.hold("drayden", "not yet")
        out = self.mc.fire(self.a, rid)
        self.assertEqual(out["status"], "deferred")
        self.assertFalse((self.hub.root / "merges").exists())
        self.mc.release("drayden", hid)
        self.assertNotIn("merged", self.events())     # release fired nothing
        self.assertEqual(len(self.mc.pending()), 1)   # still waiting on Iris
        self.assertEqual(self.mc.fire(self.a, rid)["status"], "merged")

    def test_only_drayden_holds_and_releases(self):
        with self.assertRaises(MergeRefused):
            self.mc.hold(self.sd)
        with self.assertRaises(MergeRefused):
            self.mc.hold("someone")
        hid = self.mc.hold("drayden")
        for who in (self.a, self.sd, "someone"):       # Iris can't lift his brake either
            with self.assertRaises(MergeRefused):
                self.mc.release(who, hid)
        self.assertEqual(len(self.mc.active_holds()), 1)

    def test_fire_needs_a_pending_proposal_and_reason(self):
        with self.assertRaises(MergeRefused):
            self.mc.fire(self.a, "mr-nothing")
        with self.assertRaises(MergeRefused):
            self.mc.propose(self.a, "   ")
        rid = self.mc.propose(self.a, "r")
        self.mc.fire(self.a, rid)
        with self.assertRaises(MergeRefused):          # can't replay a finished request
            self.mc.fire(self.a, rid)

    def test_no_timers_or_automatic_triggers_in_code(self):
        import re
        for mod in ("merge_control.py", "instances.py", "recall_view.py", "chainlog.py"):
            src = (ROOT / mod).read_text()
            code = src.split('"""', 2)[2]
            for bad in (r"\bimport threading", r"\bimport sched", r"\bimport asyncio",
                        r"\bsleep\(", r"Timer\(", r"\bcall_later", r"\bschedule\("):
                self.assertIsNone(re.search(bad, code), f"{bad} in {mod}")

    def test_merging_without_any_call_never_happens(self):
        self.a.remember("x", "y"); self.b.remember("x", "z")
        self.clock.tick(86400)                         # a day passes on the clock
        self.a.remember("x2", "later")
        self.assertFalse((self.hub.root / "merges").exists())
