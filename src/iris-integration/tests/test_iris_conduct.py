"""Conduct hook on the Iris ten-turn path (fake model, no network).

Added 2026-11-17 after Drayden's direction at 2:35 PM MST: the Iris harness already
runs through the unchanged base Agent loop, so the phase-five conduct hook is already
active. These tests prove the five rules plus the seam / context-discipline check on
that path, and record a known claim-pattern gap without changing the pattern.
"""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent.parent / "branches" / "base-agent-beta"))

from base_agent_beta.conduct import (REQUESTED_RESULT, SEAM_OFFER, claim_phrases)  # noqa: E402
from base_agent_beta.loop import Turn  # noqa: E402

from tests.test_ten_turn_iris import fake_sources  # noqa: E402

_spec = importlib.util.spec_from_file_location("ten_turn_iris", HERE / "scripts" / "ten_turn_iris.py")
tti = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tti)


def actions(log):
    return [r["action"] for r in log.records()]


class ReplyBrain:
    def __init__(self, text="ok"):
        self.text = text

    def propose(self, turn, ctx):
        return {"action_type": "reply", "target": "user",
                "payload": {"text": self.text}, "reason": "scripted reply"}


class ScriptBrain:
    def __init__(self, steps):
        self.steps = list(steps)

    def propose(self, turn, ctx):
        return self.steps.pop(0)


def iris_agent(tmp, brain=None, over=None):
    return tti.make_harness_agent(Path(tmp) / "agent", "review", brain=brain or ReplyBrain(), over=over)


DUMP = ("I need to sort the invoice for the kitchen job and the van insurance renewal is due and "
        "the website needs new photos and also my calendar for next week is a mess and the "
        "supplier order is late again " * 3)


class IrisConductHook(unittest.TestCase):
    def test_harness_passes_conduct_through_voice_channel_all_rules_on(self):
        cfg = tti.harness_agent_cfg({"enabled": True, "name": "fake-scripted-model"}, tti.TOOLS)
        c = cfg["conduct"]
        self.assertEqual(c["channel"], "voice")
        self.assertTrue(c["claim_check"])
        self.assertTrue(c["context_discipline_at_seam"])
        self.assertEqual(c["reply_style"]["soft_max_sentences"], 3)
        self.assertIn("voice", c["reply_style"]["applies_to_channels"])
        self.assertEqual(cfg["logs"]["conduct"], "logs/conduct.jsonl")
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td)
            self.assertEqual(a.conduct.channel, "voice")
            self.assertIsNotNone(a.discipline)
            self.assertEqual(a.cfg["logs"]["conduct"], "logs/conduct.jsonl")
            a.handle(Turn("hello"))
            log = Path(a.store.root) / a.cfg["logs"]["conduct"]
            self.assertTrue(log.is_file())
            ok, problems = a.conduct.log.verify()
            self.assertTrue(ok, problems)

    def test_ten_turn_iris_path_has_conduct_chain_claims_and_stalls(self):
        with tempfile.TemporaryDirectory() as td:
            r = tti.run(out=lambda s: None, sources=fake_sources(td), watch=[])
        c = r["conduct"]
        self.assertEqual(c["channel"], "voice")
        self.assertEqual(c["log"], "logs/conduct.jsonl")
        self.assertTrue(c["claim_check"])
        self.assertTrue(c["context_discipline_at_seam"])
        self.assertTrue(c["discipline_attached"])
        self.assertEqual(c["soft_max_sentences"], 3)
        self.assertTrue(c["chain_ok"])
        self.assertTrue(r["chains"]["conduct"])
        self.assertEqual(c["actions"].get("claim_backed"), 1)
        self.assertNotIn("claim_miss", c["actions"])
        self.assertEqual(c["actions"].get("stall_statement"), 2)
        self.assertGreaterEqual(c["n_records"], 1)

    def test_rule1_held_result_waits_for_a_seam(self):
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td)
            a.hold("Background job finished.", REQUESTED_RESULT, source="job")
            seq = a.conduct.begin_user_turn("and another thing")
            self.assertEqual(a.at_seam(10, True), [])
            a.conduct.end_user_turn(seq)
            self.assertEqual(a.at_seam(0.2, True), [])
            self.assertEqual(a.at_seam(1.5, True), ["Background job finished."])
            self.assertIn("update_delivered", actions(a.conduct.log))

    def test_rule1_on_request_never_unprompted_even_at_seam(self):
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td)
            a.hold("Minor note.")
            self.assertEqual(a.at_seam(30, True), [])

    def test_rule2_stall_is_logged_and_repeat_is_suppressed(self):
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td)
            first = a.stall("s", "no reply for 60 s", ["retrying"], "stand by")
            self.assertIsNotNone(first)
            self.assertIsNone(a.stall("s", "no reply for 60 s", ["retrying"], "stand by"))
            self.assertIn("stall_statement", actions(a.conduct.log))
            self.assertIn("stall_repeat_suppressed", actions(a.conduct.log))

    def test_rule3_replay_replays_only_the_last_turn_and_honours_a_cut_off_seq(self):
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td, brain=ReplyBrain("first answer"))
            first = a.handle(Turn("first thing"))
            a.brain = ReplyBrain("second answer")
            second = a.handle(Turn("second thing"))
            out = a.handle(Turn("Sorry, say that again?"))
            self.assertEqual(out.status, "replayed")
            self.assertEqual(out.reply, second.reply)
            a.cut_off(seq=first.spoken_seq)
            replayed = a.handle(Turn("you cut out, repeat that"))
            self.assertEqual(replayed.reply, first.reply)

    def test_rule4_voice_length_miss_is_logged_not_truncated(self):
        long_reply = "One. Two. Three. Four. Five."
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td, brain=ReplyBrain(long_reply))
            self.assertEqual(a.conduct.channel, "voice")
            out = a.handle(Turn("quick question"))
            self.assertEqual(out.reply, long_reply)
            self.assertIn("reply_length_miss", actions(a.conduct.log))

    def test_rule5_unsaved_claim_is_corrected_and_a_backed_save_stands(self):
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td, brain=ReplyBrain("I'll remember that."))
            missed = a.handle(Turn("please remember the invoice"))
            self.assertEqual(missed.reply, "I haven't saved that.")
            self.assertIn("claim_miss", actions(a.conduct.log))
            a.brain = ScriptBrain([
                {"action_type": "tool_call", "target": "memory_note",
                 "payload": {"args": {"text": "Kitchen invoice matters.", "importance": 0.9}},
                 "reason": "the user asked me to remember it"},
                {"action_type": "reply", "target": "user",
                 "payload": {"text": "Saved: the kitchen invoice note, at high importance."},
                 "reason": "saved and verified"},
            ])
            backed = a.handle(Turn("remember this, it matters"))
            self.assertEqual(backed.reply, "Saved: the kitchen invoice note, at high importance.")
            self.assertIn("claim_backed", actions(a.conduct.log))

    def test_context_discipline_offer_is_held_until_seam_not_appended(self):
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td)
            out = a.handle(Turn(DUMP))
            self.assertEqual(a.conduct.updates.pending(), [])
            self.assertEqual(a.at_seam(0.1, True), [])
            spoken = a.at_seam(1.5, True)
            self.assertEqual(len(spoken), 1)
            self.assertNotIn(spoken[0], out.reply)

    def test_context_discipline_never_fires_mid_turn_or_on_a_relay(self):
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td)
            a.handle(Turn(DUMP))
            a.conduct.begin_user_turn("still adding a thought")
            self.assertEqual(a.at_seam(30, True), [])
            self.assertEqual(a.discipline.events(), [])
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td)
            a.handle(Turn(DUMP, relay=True))
            self.assertEqual(a.at_seam(1.5, True), [])
            self.assertEqual(a.discipline.events(), [])

    def test_no_interrupt_router_and_end_call_to_chat(self):
        from base_agent_beta.conduct import REQUESTED_RESULT
        from base_agent_beta.no_interrupt import CALL_OPENING_SUMMARY, CHAT_WINDOW, SCHEDULED_TIME
        from datetime import datetime, timezone
        start = datetime(2026, 11, 17, 18, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td)
            a.route("opening recap", CALL_OPENING_SUMMARY)
            a.route("already chat", CHAT_WINDOW)
            a.hold("held result", REQUESTED_RESULT, source="tool")
            # scheduled: place with deliver_at so the router accepts it
            a.route("later tonight", SCHEDULED_TIME, deliver_at=start)
            # mid-turn: nothing is spoken
            a.conduct.begin_user_turn("still talking")
            self.assertIsNone(a.conduct.emit("should not land"))
            self.assertEqual(a.at_seam(30, True), [])
            a.conduct.end_user_turn(a.conduct.user_speaking, "still talking")
            chat = set(a.end_call())
            self.assertEqual(chat, {"opening recap", "already chat", "held result", "later tonight"})

    def test_known_gap_noted_that_plus_continuing_words_is_not_a_claim(self):
        """Known gap, reported not fixed: the claim pattern misses 'noted that' when
        more words follow (for example Iris phrasing 'Got it, noted that the kitchen
        invoice…'). Bare 'Noted—' and 'Got it, noted.' still match. Do not change
        base_agent_beta.conduct patterns in this job."""
        gap = "Got it, noted that the kitchen invoice is due Friday."
        self.assertEqual(claim_phrases(gap), [])
        self.assertEqual(claim_phrases("Got it, noted that the kitchen invoice…"), [])
        self.assertEqual(claim_phrases("Noted—"), ["Noted—"])
        self.assertEqual(claim_phrases("Got it, noted."), ["Got it, noted"])
        with tempfile.TemporaryDirectory() as td:
            a = iris_agent(td, brain=ReplyBrain(gap))
            out = a.handle(Turn("the kitchen invoice is due Friday"))
            self.assertEqual(out.reply, gap)
            self.assertNotIn("claim_miss", actions(a.conduct.log))
            self.assertNotIn("claim_backed", actions(a.conduct.log))
