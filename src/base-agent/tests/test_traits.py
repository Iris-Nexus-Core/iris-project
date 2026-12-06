import unittest
from helpers import make_agent
from base_agent.config import load_config
from base_agent.traits import UpdateQueue, StallRule, ACTIVE_FAULT, ON_REQUEST
from base_agent.datapath import Turn

CFG = load_config()


class TestInterruption(unittest.TestCase):
    def test_on_request_updates_never_come_unprompted(self):
        q = UpdateQueue(CFG)
        q.push("background search finished", ON_REQUEST)
        self.assertEqual(q.poll_unprompted(pause_s=10, user_turn_complete=True), [])
        self.assertEqual(len(q.deliver_on_request()), 1)

    def test_active_fault_waits_for_seam(self):
        q = UpdateQueue(CFG)
        q.push("log writer failing", ACTIVE_FAULT)
        self.assertEqual(q.poll_unprompted(5, user_turn_complete=False), [])   # mid-turn
        self.assertEqual(q.poll_unprompted(0.3, user_turn_complete=True), [])  # no pause
        self.assertEqual(len(q.poll_unprompted(1.5, user_turn_complete=True)), 1)

    def test_design_conversation_raises_the_bar(self):
        q = UpdateQueue(CFG)
        q.push("fault", ACTIVE_FAULT)
        self.assertEqual(q.poll_unprompted(1.5, True, "I have an idea about the design"), [])
        self.assertEqual(len(q.poll_unprompted(3.5, True, "I have an idea about the design")), 1)

    def test_updates_delivered_when_asked_in_loop(self):
        a, _ = make_agent()
        a.updates.push("Pilot's report arrived.")
        out = a.handle(Turn("t1", "user", "any updates?"))
        self.assertEqual(out.reply, "Pilot's report arrived.")


class TestStallRule(unittest.TestCase):
    def test_one_statement_with_state_actions_standby_and_unknown_cause(self):
        s = StallRule(CFG)
        msg = s.compose("s1", "no reply produced for 90 seconds", ["retrying the model call"],
                        "I will answer your last question in context when the call returns")
        self.assertIn("Cause: unknown", msg)
        self.assertIn("Corrective actions: retrying the model call", msg)
        self.assertIn("Stand-by:", msg)

    def test_no_looping_reassurance(self):
        s = StallRule(CFG)
        self.assertIsNotNone(s.compose("s1", "stalled", ["retry"], "stand by"))
        self.assertIsNone(s.compose("s1", "stalled", ["retry"], "stand by"))
        self.assertIsNotNone(s.compose("s1", "recovered partially", ["retry"], "stand by"))

    def test_cause_needs_evidence(self):
        s = StallRule(CFG)
        msg = s.compose("s2", "stalled", [], "stand by", cause="line dropped")
        self.assertIn("Cause: unknown", msg)
        self.assertNotIn("line dropped", msg)
        msg2 = s.compose("s3", "stalled", [], "stand by", cause="model timeout", cause_evidence="timeout after 60s in call log")
        self.assertIn("Cause: model timeout", msg2)

    def test_banned_reassurance_rejected(self):
        s = StallRule(CFG)
        with self.assertRaises(ValueError):
            s.compose("s4", "don't worry, all good", [], "stand by")

    def test_agent_stall_logs_event(self):
        a, _ = make_agent()
        a.stall("x", "no reply", ["retry"], "stand by")
        self.assertEqual(a.events.read()[0]["kind"], "stall")


if __name__ == "__main__":
    unittest.main()
