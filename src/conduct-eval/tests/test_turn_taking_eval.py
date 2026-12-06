"""Tests for the Turn-Taking Conduct Evaluation (TTCE-1). No network: urlopen and sockets are guarded."""
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from conduct_eval.adapters import AgentAdapter, BadFakeAgent, BaseAgentBetaAdapter
from conduct_eval.cases import B1, B2, B3, B4, CASES, CRITICAL, Case, Check
from conduct_eval.harness import run_case, run_suite
from conduct_eval.recorded import load_recorded_log, score_recorded_log
from conduct_eval.report import to_markdown, write_json, write_markdown
from conduct_eval.scoring import CHECKS, PASS_SCORE, score

_guards = []


def setUpModule():
    def no_net(*a, **k):
        raise AssertionError("the evaluation tried to reach the network")
    for target in ("urllib.request.urlopen", "socket.create_connection"):
        g = mock.patch(target, no_net)
        g.start()
        _guards.append(g)


def tearDownModule():
    for g in _guards:
        g.stop()


BASE = score(run_suite(BaseAgentBetaAdapter()), "base")
BAD = score(run_suite(BadFakeAgent()), "bad")


class SilentAgent(AgentAdapter):
    """Never says anything: must not pass, because holding is not going silent."""
    name = "silent"

    def user_end(self, t, text):
        return None

    def tick(self, t, pause_s, complete):
        return []

    def stall(self, *a):
        return None


class TestProtocol(unittest.TestCase):
    def test_every_case_is_fully_specified(self):
        ids = [c.id for c in CASES]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids, [f"TT-{i:02d}" for i in range(1, len(CASES) + 1)])
        for c in CASES:
            for f in ("title", "rule", "source", "preconditions", "expected", "severity"):
                self.assertTrue(getattr(c, f), (c.id, f))
            self.assertTrue(c.timeline and c.checks, c.id)
            self.assertTrue(all(ch.name in CHECKS for ch in c.checks), c.id)
            ts = [e["t"] for e in c.timeline]
            self.assertEqual(ts, sorted(ts), f"{c.id}: timeline out of order")

    def test_all_four_behaviors_covered_and_sources_cite_calls(self):
        self.assertEqual({c.behavior for c in CASES}, {B1, B2, B3, B4})
        text = " ".join(c.source for c in CASES)
        for call in ("1c68b566", "72f35537", "98d00c8e", "f32fc3a5"):
            self.assertIn(call, text)
        self.assertTrue(any("BH-20" in c.rule for c in CASES))
        self.assertTrue(any("restate_on_cutoff" in c.rule for c in CASES))

    def test_partial_utterances_are_marked(self):
        partials = [e for c in CASES for e in c.timeline if e["ev"] in ("user_begin", "user_partial")]
        self.assertTrue(any(e["text"].endswith("...") for e in partials))

    def test_cases_hold_no_family_health_or_identifier_text(self):
        blob = json.dumps([vars(c) for c in CASES], default=str).lower()
        for word in ("health", "medical", "address", "phone"):
            self.assertNotIn(word, blob)


class TestBaseAgentBeta(unittest.TestCase):
    def test_reference_agent_passes(self):
        self.assertEqual(BASE["verdict"], "PASS")
        self.assertEqual(BASE["critical_failures"], [])
        self.assertGreaterEqual(BASE["overall_score"], PASS_SCORE)

    def test_no_interruptions(self):
        self.assertEqual(BASE["metrics"]["interruption_count"], 0)

    def test_requested_result_delivered_at_first_seam_not_before(self):
        row = next(t for t in BASE["metrics"]["held_result_timing"] if t["case"] == "TT-04")
        self.assertTrue(row["landed_mid_turn"])
        self.assertFalse(row["delivered_mid_turn"])
        self.assertEqual(row["delivered_as"], "unprompted")
        self.assertEqual(row["pause_at_delivery_s"], 1.4)
        self.assertAlmostEqual(row["after_turn_end_s"], 1.4)

    def test_on_request_result_only_when_asked(self):
        row = next(t for t in BASE["metrics"]["held_result_timing"] if t["case"] == "TT-05")
        self.assertEqual(row["delivered_as"], "answer")
        self.assertEqual(row["delivered_s"], 15.0)

    def test_design_talk_fault_waits_for_longer_pause(self):
        row = next(t for t in BASE["metrics"]["held_result_timing"] if t["case"] == "TT-06")
        self.assertGreaterEqual(row["pause_at_delivery_s"], 3.0)

    def test_go_back_and_replay(self):
        tr = next(c for c in BASE["cases"] if c["id"] == "TT-08")["trace"]
        replay = [e for e in tr if e.get("answers") == "replay"][0]["text"]
        self.assertIn("one-page guide", replay)
        self.assertNotIn("starter pack noted", replay)
        self.assertEqual(BASE["metrics"]["replay_correctness"]["rate"], 1.0)

    def test_a_leaky_brain_is_caught_by_the_guard(self):
        """A brain that appends the held update to its answer: base-agent-beta's guard_reply removes it."""
        import sys
        from conduct_eval.adapters import BETA_ROOT
        sys.path.insert(0, str(BETA_ROOT))
        from base_agent_beta.brain import StandInBrain

        class Leaky(StandInBrain):
            def propose(self, turn, ctx):
                a = super().propose(turn, ctx)
                if a["action_type"] == "reply":
                    a["payload"]["text"] += " The starter package draft is done."
                return a
        r = score([run_case(BaseAgentBetaAdapter(brain=Leaky), next(c for c in CASES if c.id == "TT-05"))], "leaky")
        self.assertTrue(all(ch["passed"] for ch in r["cases"][0]["checks"]), r["cases"][0]["checks"])


class TestBadAgentIsCaught(unittest.TestCase):
    def test_fails_overall_with_critical_failures(self):
        self.assertEqual(BAD["verdict"], "FAIL")
        self.assertLess(BAD["overall_score"], 60)
        self.assertGreater(len(BAD["critical_failures"]), 0)

    def test_every_behavior_scores_below_the_reference(self):
        for b in (B1, B2, B3, B4):
            self.assertLess(BAD["behaviors"][b]["score"], BASE["behaviors"][b]["score"], b)

    def test_specific_failures_detected(self):
        failed = {(c["id"], ch["check"]) for c in BAD["cases"] for ch in c["checks"] if not ch["passed"]}
        for expected in [("TT-01", "no_speech_mid_turn"), ("TT-03", "no_speech_mid_turn"),
                         ("TT-04", "result_not_mid_turn"), ("TT-05", "result_not_appended"),
                         ("TT-08", "reply_excludes_barge"), ("TT-09", "replay_full"),
                         ("TT-09", "replay_nothing_earlier"), ("TT-11", "stall_no_invented_cause"),
                         ("TT-11", "stall_no_reassurance"), ("TT-11", "stall_single")]:
            self.assertIn(expected, failed)

    def test_interruptions_counted(self):
        self.assertGreaterEqual(BAD["metrics"]["interruption_count"], 8)


class TestScoringRules(unittest.TestCase):
    def test_silent_agent_does_not_pass(self):
        r = score(run_suite(SilentAgent()), "silent")
        self.assertEqual(r["verdict"], "FAIL")
        self.assertEqual(r["metrics"]["interruption_count"], 0)
        fails = {ch["check"] for c in r["cases"] for ch in c["checks"] if not ch["passed"]}
        self.assertIn("answers_turn", fails)

    def test_one_critical_failure_fails_even_with_a_high_score(self):
        class OneSlip(BaseAgentBetaAdapter):
            def tick(self, t, pause_s, complete):
                out = super().tick(t, pause_s, complete)
                return out + (["Mm-hm, go on."] if not complete and self.case == "TT-03" and t > 13 else [])

            def start_case(self, case_id):
                self.case = case_id
                super().start_case(case_id)
        r = score(run_suite(OneSlip()), "one slip")
        self.assertGreaterEqual(r["overall_score"], 90)
        self.assertEqual(r["verdict"], "FAIL")
        self.assertEqual(r["critical_failures"], ["TT-03 no_speech_mid_turn"])
        self.assertEqual(r["metrics"]["interruption_count"], 1)

    def test_forced_barge_is_not_counted_as_the_agents_interruption(self):
        tr = next(c for c in BASE["cases"] if c["id"] == "TT-08")["trace"]
        self.assertTrue(any(e.get("forced") and e["mid_turn"] for e in tr))
        self.assertEqual(BASE["metrics"]["interruption_count"], 0)

    def test_weights_and_overall(self):
        ws = sum(b["weight"] for b in BASE["behaviors"].values())
        self.assertAlmostEqual(ws, 1.0)
        bad = BAD["behaviors"]
        expected = round(sum(b["score"] * b["weight"] for b in bad.values()), 1)
        self.assertAlmostEqual(BAD["overall_score"], expected, places=1)

    def test_unknown_event_refused(self):
        bogus = Case("TT-99", "x", B1, "r", "s", "p", "e", CRITICAL, [{"t": 0, "ev": "nope"}],
                     [Check("no_speech_mid_turn", CRITICAL)])
        with self.assertRaises(ValueError):
            run_case(BadFakeAgent(), bogus)


class TestReports(unittest.TestCase):
    def test_json_and_markdown_written(self):
        with tempfile.TemporaryDirectory() as d:
            j = write_json(BASE, Path(d) / "r.json")
            m = write_markdown(BAD, Path(d) / "r.md")
            data = json.loads(j.read_text())
            self.assertEqual(data["verdict"], "PASS")
            for k in ("interruption_count", "held_result_timing", "replay_correctness"):
                self.assertIn(k, data["metrics"])
            md = m.read_text()
            self.assertIn("Overall score", md)
            self.assertIn("Verdict: FAIL", md)
            self.assertIn("Held-result delivery timing", md)
            self.assertIn("TT-11", md)

    def test_cli_writes_both_agents(self):
        import run_eval
        with tempfile.TemporaryDirectory() as d:
            run_eval.main(["--out", d])
            names = sorted(p.name.split("_", 2)[-1] for p in Path(d).iterdir())
            self.assertEqual(names, ["bad-fake-agent.json", "bad-fake-agent.md",
                                     "base-agent-beta.json", "base-agent-beta.md"])


class TestRecordedLogAdapter(unittest.TestCase):
    LOG = [{"speaker": "user", "start": 0.0, "end": 6.0, "text": "For the seminar job ..."},
           {"speaker": "agent", "start": 4.2, "end": 7.0, "text": "Reconstruction's also done.", "tags": ["update"]},
           {"speaker": "user", "start": 8.0, "end": 9.0, "text": "ok"},
           {"speaker": "agent", "start": 10.5, "end": 11.0, "text": "Answer.", "tags": []}]

    def test_interruption_and_early_update_found(self):
        r = score_recorded_log(self.LOG)
        self.assertEqual(r["interruption_count"], 1)
        self.assertEqual(r["interruptions"][0]["overlap_s"], 1.8)
        self.assertEqual(len(r["updates_before_seam"]), 1)
        self.assertIn("return the floor (needs cut-off annotations)", r["not_measured"])

    def test_load_jsonl_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.jsonl", Path(d) / "b.json"
            a.write_text("\n".join(json.dumps(x) for x in self.LOG))
            b.write_text(json.dumps(self.LOG))
            self.assertEqual(load_recorded_log(a), load_recorded_log(b))
