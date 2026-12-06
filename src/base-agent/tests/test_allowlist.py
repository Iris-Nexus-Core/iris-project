import json, unittest
from helpers import make_agent
from base_agent.allowlist import AllowList
from base_agent.datapath import Turn
from base_agent.decide import ModelBackend


class TestAllowList(unittest.TestCase):
    def test_empty_allowlist_denies_everything(self):
        al = AllowList()
        self.assertFalse(al.permits("reply", "user"))

    def test_unlisted_target_denied(self):
        al = AllowList({"tool": ["trades_language"]})
        self.assertTrue(al.permits("tool", "trades_language"))
        self.assertFalse(al.permits("tool", "send_email"))

    def test_base_config_denies_tools(self):
        a, _ = make_agent()  # base allow list has no "tool" entry
        out = a.handle(Turn("t1", "user", "tool: opportunity_crawl now"))
        self.assertFalse(out.verified)
        self.assertEqual(a.events.read()[0]["kind"], "denied")

    def test_unknown_action_denied_and_logged(self):
        class Rogue(ModelBackend):
            def complete(self, ctx):
                return json.dumps({"action_type": "send_sms", "target": "+440000", "payload": {}})
        a, _ = make_agent(backend=Rogue())
        out = a.handle(Turn("t1", "user", "text my client"))
        self.assertFalse(out.verified)
        self.assertIn("denied", out.reply)


if __name__ == "__main__":
    unittest.main()
