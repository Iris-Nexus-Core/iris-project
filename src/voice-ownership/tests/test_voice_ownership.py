import json, sys, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
FIX = HERE / "fixtures"

import adapter
import context_packager as cp
import triage as tr
import voice_layer as vl
import interrupt as it


class TestAdapter(unittest.TestCase):
    def test_select_by_config(self):
        self.assertIsInstance(adapter.get_transport({"transport": "mock"}), adapter.MockTransport)
        self.assertIsInstance(adapter.get_transport({"transport": "grokbot_window"}), adapter.GrokBotWindowTransport)
        self.assertIsInstance(adapter.get_transport({"transport": "xai_api"}), adapter.XaiApiTransport)
        with self.assertRaises(ValueError):
            adapter.get_transport({"transport": "nope"})

    def test_all_satisfy_protocol(self):
        for cls in adapter.REGISTRY.values():
            self.assertIsInstance(cls({}), adapter.Transport)

    def test_mock_send(self):
        t = adapter.MockTransport(canned=["hello"])
        pkg = cp.build("hi", root=FIX / "memory")
        r = t.send(pkg)
        self.assertEqual(r.text, "hello"); self.assertEqual(r.transport, "mock")
        self.assertTrue(t.health()["ok"])

    def test_stubs_raise(self):
        t = adapter.get_transport({"transport": "xai_api"})
        with self.assertRaises(NotImplementedError):
            t.send(None)
        self.assertFalse(t.health()["ok"])

    def test_window_transport_refuses_until_target_confirmed(self):
        # 2026-12-01: grokbot_window is implemented for the box app; with live_sends_enabled false it must refuse.
        import importlib, sys as _s
        _s.path.insert(0, str(Path(__file__).resolve().parents[1] / "launcher"))
        G = importlib.import_module("grokbot_window")
        if G.CFG.get("live_sends_enabled"):
            self.skipTest("live sends enabled on purpose")
        with self.assertRaises(PermissionError):
            G.guard()

    def test_live_config_is_mock_and_secret_free(self):
        cfg = adapter.load_config()
        self.assertEqual(cfg["transport"], "mock")
        raw = json.dumps(cfg).lower()
        self.assertNotIn("xai-", raw)          # no key-looking value
        self.assertEqual(cfg["xai_api"]["api_key_env"], "XAI_API_KEY")


class TestPackager(unittest.TestCase):
    def test_priority_and_budget(self):
        pkg = cp.build("What's next?", root=FIX / "memory", token_budget=400)
        names = [p.name for p in pkg.pieces]
        self.assertEqual(names[0], "identity_core")
        self.assertLessEqual(pkg.est_tokens, 400)
        recent = next(p for p in pkg.pieces if p.name == "recent_turns")
        self.assertTrue(recent.truncated)
        self.assertIn("turn 199", recent.text)      # newest kept (tail)
        self.assertNotIn("turn 0:", recent.text)

    def test_missing_files_skipped(self):
        pkg = cp.build("x", root=FIX / "memory")
        self.assertNotIn("pinned", [p.name for p in pkg.pieces])

    def test_chat_window_format(self):
        pkg = cp.build("Hello Iris", root=FIX / "memory", fmt="chat_window")
        self.assertIsInstance(pkg.payload, str)
        self.assertTrue(pkg.payload.rstrip().endswith("Hello Iris"))
        self.assertIn("--- identity_core ---", pkg.payload)

    def test_api_format(self):
        pkg = cp.build("Hello Iris", root=FIX / "memory", fmt="api")
        msgs = pkg.payload
        self.assertEqual(msgs[0]["role"], "system"); self.assertIn("IDENTITY_CORE", msgs[0]["content"])
        self.assertEqual(msgs[-1], {"role": "user", "content": "Hello Iris"})
        json.dumps(msgs)

    def test_extra_piece_and_tiny_budget_drops(self):
        pkg = cp.build("x", root=FIX / "memory", token_budget=60,
                       extra=[("iris_note", "note " * 50, 9, "context", 0.2)])
        self.assertIn("iris_note", pkg.dropped)

    def test_summary_has_no_content(self):
        s = json.dumps(cp.summary(cp.build("secret words", root=FIX / "memory")))
        self.assertNotIn("Drayden said", s); self.assertNotIn("secret words", s)


def fx(name):
    return (FIX / "responses" / name).read_text()


class TestTriage(unittest.TestCase):
    def test_assistant_heavy(self):
        r = tr.triage(fx("assistant_heavy.txt"))
        self.assertGreaterEqual(r.stats["borrowed"], 3)
        self.assertGreaterEqual(r.stats["boilerplate"], 1)
        for bad in ("Great question", "happy to help", "hope this helps", "##", "**", "- "):
            self.assertNotIn(bad, r.spoken)
        self.assertIn("doesn't", r.spoken)
        self.assertIn("<pause>", r.spoken)

    def test_disclaimer_and_code(self):
        r = tr.triage(fx("disclaimer_code.txt"))
        self.assertNotIn("As an AI", r.spoken)
        self.assertNotIn("financial advice", r.spoken)
        self.assertNotIn("print(", r.spoken); self.assertNotIn("|", r.spoken)
        self.assertNotIn("anything else", r.spoken)
        self.assertIn("API", r.spoken)

    def test_clean_iris_mostly_kept(self):
        r = tr.triage(fx("clean_iris.txt"))
        self.assertEqual(r.stats["borrowed"], 0)
        self.assertIn("on-off comparison", r.spoken)

    def test_long_sentence_split(self):
        r = tr.triage("The supervisor restarts the pulls, and it watches both recognizers, "
                      "and it raises a red alert on every drop, so nothing fails silently.", max_sentence_words=10)
        self.assertGreaterEqual(r.stats["spoken_sentences"], 2)

    def test_rewrite_hook_called(self):
        r = tr.triage("The feed is fine.", rewrite_hook=lambda s: "HOOK:" + s)
        self.assertTrue(r.spoken.startswith("HOOK:"))


class TestVoiceLayer(unittest.TestCase):
    def test_spec_higher_than_personf(self):
        spec = vl.target_spec()
        self.assertGreater(spec["pitch"]["f0_center_hz"][0], spec["pitch"]["personf_f0_median_hz"])
        self.assertGreater(spec["pitch"]["raise_semitones_approx"], 0)
        self.assertIn("cloning PersonF or any Grok preset", spec["forbidden"])

    def test_no_synthesis(self):
        e = vl.NotBuiltEngine(); e.configure({})
        with self.assertRaises(NotImplementedError):
            e.synthesize_stream("hello")


class TestInterrupt(unittest.TestCase):
    def X(self, **kw):
        base = dict(user_speech_onset=True, user_speech_ms=600, words_left_in_clause=10,
                    words_left_in_thought=20, importance=0.3)
        base.update(kw); return it.YieldInput(**base)

    def test_no_onset(self):
        self.assertIsNone(it.decide_yield(self.X(user_speech_onset=False)))

    def test_backchannel_ignored(self):
        self.assertIsNone(it.decide_yield(self.X(user_speech_ms=150)))

    def test_urgent(self):
        self.assertEqual(it.decide_yield(self.X(user_urgent=True, user_speech_ms=50, importance=1.0)), it.YIELD_NOW)

    def test_finish_thought(self):
        self.assertEqual(it.decide_yield(self.X(importance=0.9, words_left_in_thought=6)), it.FINISH_THOUGHT)

    def test_finish_clause(self):
        self.assertEqual(it.decide_yield(self.X(words_left_in_clause=3)), it.FINISH_CLAUSE)

    def test_default_yield(self):
        self.assertEqual(it.decide_yield(self.X()), it.YIELD_NOW)

    def test_high_importance_long_thought_yields(self):
        self.assertEqual(it.decide_yield(self.X(importance=0.95, words_left_in_thought=30)), it.YIELD_NOW)


class TestPipeline(unittest.TestCase):
    def test_end_to_end_mock(self):
        cfg = {"transport": "mock"}
        t = adapter.get_transport(cfg); t.canned = [fx("assistant_heavy.txt")]
        pkg = cp.build("How's the load?", root=FIX / "memory", fmt="chat_window")
        r = tr.triage(t.send(pkg).text)
        self.assertTrue(r.spoken); self.assertNotIn("Great question", r.spoken)


if __name__ == "__main__":
    unittest.main()
