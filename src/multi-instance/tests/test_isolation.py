"""Item 3: each live instance keeps its own untouched perception window."""
from common import Base
from instances import IsolationError, file_sha
from merge_control import MergeController


class TestIsolation(Base):
    def setUp(self):
        super().setUp()
        self.a = self.iris(wid="EXAMPLE-call-A")
        self.b = self.iris("phone-app", "text", wid="EXAMPLE-call-B")

    def test_cannot_read_another_instances_store_or_perception(self):
        self.b.remember("secret", "only B knows")
        self.b.perceive({"text": "B heard this"})
        with self.assertRaises(IsolationError):
            self.hub.read_store(self.a, self.b.instance_id)
        with self.assertRaises(IsolationError):
            self.hub.read_perception(self.a, self.b.instance_id)
        self.assertEqual(self.a.own_memories(), [])
        self.assertEqual(self.a.own_perception(), [])

    def test_cannot_write_with_another_instances_window(self):
        with self.assertRaises(IsolationError):
            self.a.remember("k", "x", window=self.b.window)
        with self.assertRaises(IsolationError):
            self.a.perceive({"window_id": "EXAMPLE-call-B", "text": "x"})

    def test_cannot_supersede_what_it_has_not_been_shown(self):
        theirs = self.b.remember("mic", "Brio")
        with self.assertRaises(IsolationError):
            self.a.remember("mic", "headset", supersedes=[theirs["mem_id"]],
                            supersede_reason="r")

    def test_window_copy_cannot_alter_the_original(self):
        w = self.a.window
        w["feel"] = "tampered"; w["richness"] = "text"
        self.assertEqual(self.a.window["feel"], "test window")
        self.assertEqual(self.a.remember("k", "v")["window"]["richness"], "text+waveform")

    def test_activity_in_one_never_changes_the_other(self):
        before = {n: file_sha(self.a._dir / n) for n in ("store.jsonl", "window.json", "perception.jsonl")}
        for i in range(5):
            self.b.remember(f"k{i}", f"v{i}")
            self.b.perceive({"text": f"turn {i}"})
        after = {n: file_sha(self.a._dir / n) for n in before}
        self.assertEqual(before, after)

    def test_merge_leaves_every_window_and_perception_untouched(self):
        self.a.remember("k", "a"); self.a.perceive({"text": "A turn"})
        self.b.remember("k", "b"); self.b.perceive({"text": "B turn"})
        before = self.hub._fingerprints()
        mc = MergeController(self.hub)
        out = mc.fire(self.a, mc.propose(self.a, "r"))
        self.assertEqual(before, self.hub._fingerprints())
        # perception never crosses, even after the merge
        with self.assertRaises(IsolationError):
            self.hub.read_perception(self.a, self.b.instance_id)
        self.assertNotIn("B turn", out["path"].read_text())

    def test_after_merge_supersede_by_view_is_allowed_for_recipients_only(self):
        theirs = self.b.remember("mic", "Brio")
        mc = MergeController(self.hub)
        mc.fire(self.a, mc.propose(self.a, "r", include=[self.a.instance_id, self.b.instance_id]))
        self.clock.tick()
        self.a.remember("mic", "headset", supersedes=[theirs["mem_id"]], supersede_reason="header")
        c = self.iris("ipad-app", "text", wid="EXAMPLE-call-C")   # not in that merge
        with self.assertRaises(IsolationError):
            c.remember("mic", "x", supersedes=[theirs["mem_id"]], supersede_reason="r")
