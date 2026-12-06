"""Protected invariant: the full text of the agent's own prior replies stays in context.
These tests fail if any registered variant strips, trims or alters an own reply."""
import json, unittest
from helpers import make_agent
from base_agent.config import load_config
from base_agent.datapath import Turn
from base_agent.decide import ModelBackend
from base_agent.errors import ProtectedInvariantError
from base_agent.perception import VARIANTS, PerceptiveWindow, build_context

LONG = ("This is a deliberately long reply with punctuation, numbers 1,234 and "
        "a second sentence. " * 40).strip()


class TestPerceptiveWindow(unittest.TestCase):
    def _window(self):
        w = PerceptiveWindow()
        w.add("t1", "user", "first")
        w.add("t1-r", "agent", LONG)
        w.add("t2", "user", "second")
        w.add("t2-r", "agent", "Short reply.")
        return w

    def test_every_registered_variant_keeps_own_replies_verbatim(self):
        w = self._window()
        for name, fn in VARIANTS.items():
            with self.subTest(variant=name):
                ctx = fn(w, "", "", {"speaker": "user", "text": "now", "clip_ref": None})
                for reply in w.own_replies:
                    self.assertIn(reply, ctx)

    def test_stripping_variant_is_caught_at_runtime(self):
        VARIANTS["bad_strip"] = lambda w, s, r, c: "summary only"
        try:
            with self.assertRaises(ProtectedInvariantError):
                build_context("bad_strip", self._window(), "", "", {"speaker": "user", "text": "x"})
        finally:
            del VARIANTS["bad_strip"]

    def test_config_cannot_disable_window(self):
        with self.assertRaises(ProtectedInvariantError):
            load_config(overrides={"perceptive_window": {"strip_own_replies": True}})
        with self.assertRaises(ProtectedInvariantError):
            load_config(overrides={"perceptive_window": {"keep_own_replies_full_text": False}})

    def test_live_loop_passes_prior_replies_to_model(self):
        seen = []
        class Spy(ModelBackend):
            def complete(self, ctx):
                seen.append(ctx)
                return json.dumps({"action_type": "reply", "target": "user",
                                   "payload": {"text": f"Reply number {len(seen)}."}})
        for cfg in (None, "config/pilot_v1.json"):
            seen.clear()
            a, _ = make_agent(cfg, backend=Spy())
            for i in range(3):
                a.handle(Turn(f"t{i}", "user", f"msg {i}"))
            self.assertIn("Reply number 1.", seen[2])
            self.assertIn("Reply number 2.", seen[2])


if __name__ == "__main__":
    unittest.main()
