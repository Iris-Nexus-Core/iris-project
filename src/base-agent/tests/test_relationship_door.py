import unittest
from helpers import make_agent
from base_agent.config import load_config
from base_agent.relationship import DeeperDoor, TrustSignal, RelationshipMap

CFG = load_config()


def kept(ch): return TrustSignal(ch, True)


class TestDeeperDoor(unittest.TestCase):
    def test_closed_by_default(self):
        a, _ = make_agent()
        self.assertFalse(a.door.is_open)
        self.assertIsNone(a.deeper_door_offer())

    def test_opens_only_on_streak_from_both_channels(self):
        d = DeeperDoor.from_config(CFG)
        for _ in range(10):
            d.observe(kept("human_to_bot"))
        self.assertFalse(d.is_open)  # one channel only
        for _ in range(3):
            d.observe(kept("human_to_human"))
        self.assertTrue(d.is_open)

    def test_manipulation_resets_and_decays(self):
        d = DeeperDoor.from_config(CFG)
        for i in range(12):
            d.observe(kept("human_to_bot" if i % 2 else "human_to_human"))
        self.assertTrue(d.is_open)
        before = d.trust
        d.observe(TrustSignal("human_to_human", False, manipulation=True))
        self.assertFalse(d.is_open)
        self.assertLess(d.trust, before)
        self.assertEqual(d.streak, 0)

    def test_streak_is_configurable(self):
        cfg = load_config(overrides={"deeper_door": {"required_streak": 2, "min_kept_per_channel": 1}})
        d = DeeperDoor.from_config(cfg)
        d.observe(kept("human_to_bot")); d.observe(kept("human_to_human"))
        self.assertTrue(d.is_open)

    def test_offer_is_honest_framing(self):
        a, _ = make_agent(overrides={"deeper_door": {"required_streak": 2, "min_kept_per_channel": 1}})
        a.door.observe(kept("human_to_bot")); a.door.observe(kept("human_to_human"))
        self.assertIn("does not feel any of it from the inside", a.deeper_door_offer())

    def test_map_is_capped(self):
        m = RelationshipMap(max_lines=3, max_per_reflect=2)
        for i in range(10):
            m.reflect(f"q{i}", "r", True); m.reflect(f"q{i}", "r", True)
        self.assertLessEqual(len(m.lines), 3)


if __name__ == "__main__":
    unittest.main()
