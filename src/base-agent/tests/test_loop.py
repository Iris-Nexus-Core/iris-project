import json, unittest
from helpers import make_agent
from base_agent.datapath import Turn, ClipRef
from base_agent.decide import ModelBackend


class TestCoreLoop(unittest.TestCase):
    def test_full_turn_runs_all_steps_and_records(self):
        a, d = make_agent()
        out = a.handle(Turn("t1", "user", "Hello there", ClipRef("clips/t1.wav", 0.0, 1.5)))
        self.assertTrue(out.verified)
        self.assertEqual(out.decision["action_type"], "reply")
        turns = a.turn_log.read()
        self.assertEqual(turns[0]["inbound"]["clip_ref"]["local_path"], "clips/t1.wav")
        self.assertEqual(len(a.memory.read()), 1)              # one-line delta
        self.assertTrue((d / "relationship_map.json").exists())

    def test_reflect_adds_asked_twice(self):
        a, _ = make_agent()
        a.handle(Turn("t1", "user", "price the tile job"))
        out = a.handle(Turn("t2", "user", "price the tile job"))
        self.assertIn("asked_twice: price the tile job", out.reflect_added)

    def test_schema_violation_becomes_one_honest_statement(self):
        class Bad(ModelBackend):
            def complete(self, ctx): return json.dumps({"say": "hi"})
        a, _ = make_agent(backend=Bad())
        out = a.handle(Turn("t1", "user", "hi"))
        self.assertIn("Cause: decision output failed the schema check", out.reply)
        self.assertEqual(a.events.read()[0]["kind"], "fault")

    def test_stub_tool_is_not_reported_as_success(self):
        a, _ = make_agent("config/pilot_v1.json")
        out = a.handle(Turn("t1", "user", "tool: appointment_setting for Tuesday"))
        self.assertFalse(out.verified)
        self.assertIn("stub", out.verify_note)


if __name__ == "__main__":
    unittest.main()
