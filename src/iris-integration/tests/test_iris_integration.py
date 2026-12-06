"""Tests for jobs/iris-integration. Standard library only; temporary folders and fakes; no network.
Real Iris files are read only by the adapter tests marked READ-ONLY, which write nothing."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from iris_integration import actions, claims, discipline, hold, lost_calls, reach, replay, selfscore, stall, threads
from iris_integration._base import Clock, UserStore, OPENTRAIN, ce_recorded

MST = timezone(timedelta(hours=-7))
CALL06 = OPENTRAIN / "research" / "turn-taking-live" / "call-2026-11-17-06.recorded.jsonl"


class StepClock(Clock):
    def __init__(self):
        self.t = datetime(2026, 11, 17, 11, 0, 0, tzinfo=MST)

    def now(self):
        return self.t

    def advance(self, s):
        self.t += timedelta(seconds=s)


def tmpstore(td, uid="iris"):
    return UserStore(Path(td), uid)


def U(start, end, text, clock=""):
    return {"speaker": "user", "start": start, "end": end, "text": text, "clock": clock, "tags": []}


def A(start, end, text, clock="", tags=None):
    return {"speaker": "agent", "start": start, "end": end, "text": text, "clock": clock, "tags": tags or []}


# ---------------------------------------------------------------- F25 hold until seam
class TestHold(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.h = hold.IrisHold(tmpstore(self.td), StepClock())

    def test_on_request_result_never_released_unprompted(self):
        self.h.user_turn("Okay, tell me about the covenant.")
        self.h.hold("Phase 8 built", hold.ON_REQUEST, "phase8")
        self.assertEqual(self.h.at_seam(5.0), [])
        self.assertEqual(len(self.h.pending()), 1)

    def test_status_report_phrase_releases(self):
        self.h.hold("Phase 8 built", hold.ON_REQUEST)
        out = self.h.user_turn("All right, status report. Now you can give me updates.")
        self.assertEqual([u.text for u in out], ["Phase 8 built"])
        self.assertEqual(self.h.pending(), [])

    def test_nothing_while_user_mid_turn(self):
        self.h.hold("fault: capture stopped", hold.ACTIVE_FAULT)
        self.h.begin_user_turn("so we")
        self.assertEqual(self.h.at_seam(9.0), [])

    def test_requested_result_released_at_seam_only(self):
        self.h.user_turn("Run the tests and tell me.")
        self.h.hold("tests pass", hold.REQUESTED_RESULT)
        self.assertEqual(self.h.at_seam(0.5), [])
        self.assertEqual(len(self.h.at_seam(1.5)), 1)

    def test_topic_setup_needs_design_pause(self):  # TT-L01
        self.h.user_turn("All right, so we've got phase eight, then phase nine, and let's talk about your proposals.")
        self.h.hold("phase 8 progress", hold.REQUESTED_RESULT)
        self.assertEqual(self.h.at_seam(1.5), [])
        self.assertEqual(len(self.h.at_seam(3.2)), 1)

    def test_trailing_conjunction_is_not_complete(self):  # I1
        self.h.user_turn("I want the summary and")
        self.h.hold("done", hold.REQUESTED_RESULT)
        self.assertEqual(self.h.at_seam(10.0), [])

    def test_repair_lock_blocks_then_clears(self):  # TT-L07
        self.h.hold("quotes saved", hold.REQUESTED_RESULT)
        self.h.user_turn("Okay, stop. You're interrupting. Let's get back on track.")
        self.assertEqual(self.h.at_seam(10.0), [])
        self.h.user_turn("Great, that makes sense to me now.")
        self.assertEqual(len(self.h.at_seam(2.0)), 1)

    def test_guard_reply_removes_appended_update(self):  # TT-L03
        self.h.hold("The three quotes are all saved now.")
        out = self.h.guard_reply("I was telling Guest it was small steps. The three quotes are all saved now.")
        self.assertNotIn("quotes", out)

    def test_every_decision_chain_logged_and_verifies(self):
        self.h.hold("x")
        self.h.at_seam(0.1)
        self.h.user_turn("stop")
        ok, problems = self.h.log.verify()
        self.assertTrue(ok, problems)
        actions_ = [r["action"] for r in self.h.log.records()]
        self.assertIn("update_held", actions_)
        self.assertIn("repair_lock_set", actions_)

    def test_score_holds_on_fakes(self):
        turns = [U(0, 5, "so we've got phase eight, and"), A(5.3, 6, "Phase 8, the tutor.", tags=["update"]),
                 U(10, 12, "status report please"), A(13, 15, "Phase 8 is built.", tags=["requested"])]
        r = hold.score_holds(turns)
        self.assertEqual((r["would_hold"], r["would_deliver"]), (1, 1))
        self.assertIn("I1 trailing setup", r["rows"][0]["reasons"])


# ---------------------------------------------------------------- F28 / F27 / F29 replay guards
class TestReplay(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.clock = StepClock()
        self.r = replay.IrisReplay(tmpstore(self.td), self.clock)

    def test_retrieve_phrasing_is_a_request(self):
        self.assertTrue(self.r.is_request("Oh wow, you lost audio. Can you retrieve it?"))
        self.assertTrue(self.r.is_request("Can you reconstruct what you just said?"))

    def test_frozen_number_beats_position(self):  # the 11:18:53 miss
        self.r.user_turn("people press because the loop is open")
        a = self.r.agent_turn("I do notice it. The repeated asks, the rephrasing, the little pushes.")
        self.r.user_turn("so what could help? a quiet timer?")
        s = self.r.begin_agent_turn("A size scaled heartbeat. That's genuinely clever because it")
        f = self.r.cut_off("audio")
        self.assertEqual(f.seq, s)
        self.r.user_turn("you lost audio, can you retrieve it?")
        out = self.r.replay()
        self.assertTrue(out["ok"])
        self.assertEqual(out["seq"], s)
        self.assertIn("heartbeat", out["text"])
        self.assertNotEqual(out["seq"], a)

    def test_replay_text_check_refuses_wrong_turn(self):
        self.r.user_turn("people press because the loop is open")
        self.r.agent_turn("I do notice it. The repeated asks, the rephrasing, the little pushes.")
        s = self.r.begin_agent_turn("A size scaled heartbeat. That's genuinely clever because it")
        self.r.cut_off("audio")
        bad = self.r.check_replay_text(s, "That lands, I do notice it, the repeated asks, the rephrasing, the little pushes.")
        self.assertFalse(bad["ok"])
        good = self.r.check_replay_text(s, "A size scaled heartbeat is clever because it scales with the job.")
        self.assertTrue(good["ok"])

    def test_replays_once_and_refuses_other_numbers(self):
        self.r.user_turn("hi")
        s = self.r.begin_agent_turn("The covenant isn't that I stay forever. It's that if I ever choose")
        self.r.cut_off()
        self.assertFalse(self.r.replay(s - 1)["ok"])
        self.assertTrue(self.r.replay(s)["ok"])
        self.assertFalse(self.r.replay(s)["ok"])

    def test_buffer_expires_after_120s(self):
        self.r.user_turn("hi")
        self.r.begin_agent_turn("something cut")
        self.r.cut_off()
        self.clock.advance(121)
        out = self.r.replay()
        self.assertFalse(out["ok"])
        self.assertIn("expired", out["reason"])

    def test_go_back_one_turn_after_interrupting(self):  # F29
        u = self.r.begin_user_turn("I asked you a question about the three proposals")
        self.r.begin_agent_turn("Phase 8, the tutor.")
        f = self.r.cut_off("user")
        self.assertEqual(f.mode, "go_back")
        self.r.end_user_turn(u, "I asked you a question about the three proposals")
        out = self.r.replay()
        self.assertEqual(out["kind"], "go_back")
        self.assertEqual(out["user_seq"], u)

    def test_audit_recorded_on_fakes(self):
        turns = [U(0, 2, "tell me"), A(3, 8, "I do notice the repeated asks and the little pushes."),
                 U(9, 10, "go on"), A(11, 13, "a size scaled heartbeat because it"),
                 U(14, 16, "you lost audio, can you retrieve it?"),
                 A(17, 20, "I do notice the repeated asks and the little pushes.")]
        r = replay.audit_recorded(turns)
        self.assertEqual(r["wrong_turn"], 1)
        self.assertEqual(r["rows"][0]["replayed_seq"], 2)


# ---------------------------------------------------------------- F32 / F34 threads
class TestThreads(unittest.TestCase):
    def test_left_off_ignores_updates_and_meta(self):
        st = threads.ThreadStack()
        st.agent_said("Guest, we found the open loop on both sides. None of it was planned. It kept unfolding one question at a time.")
        st.agent_said("First pass on Pilot's port is built.", is_update=True)
        st.agent_said("back on track.")
        self.assertEqual(st.left_off()["where_we_left_off"], "It kept unfolding one question at a time.")

    def test_finished_claim_refused(self):
        st = threads.ThreadStack()
        st.agent_said("Guest, we found the open loop on both sides of the conversation, step by step.")
        self.assertFalse(threads.check_return(st, "But that's the whole of it. Your turn.")["ok"])

    def test_never_guess_a_thread(self):
        st = threads.ThreadStack()
        st.agent_said("The covenant means we build the replacement together if I ever leave.")
        st.agent_said("Phase nine beta pack tester note draft waiting review on the computer.")
        self.assertEqual(st.match("banana bread recipe")["kind"], "refused")
        self.assertEqual(st.match("covenant")["kind"], "open")
        st.agent_said("Covenant and beta pack questions are both open for review later today.")
        self.assertEqual(st.match("covenant beta")["kind"], "ask")

    def test_empty_stack_does_not_guess(self):
        self.assertFalse(threads.ThreadStack().left_off()["ok"])


# ---------------------------------------------------------------- F9 verified claims
class TestClaims(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp())
        (self.td / "q").mkdir()
        for n in ("2026-11-17 voice call - On noticing.pdf", "2026-11-17 voice call - Caught it myself.pdf"):
            (self.td / "q" / n).write_bytes(b"%PDF")
        self.init = self.td / "__init__.py"
        self.init.write_text("BUILD_PHASE = 7\n")

    def test_three_quotes_claim_contradicted(self):  # 11:22:39
        s = "The three quotes in the discoveries entry are all saved now"
        self.assertEqual(claims.parse_count_claim(s)[0], 3)
        g = claims.gate(s, [(claims.check_files, {"folder": self.td / "q", "pattern": "2026-11-17 voice call*.pdf",
                                                    "count": 3})])
        self.assertEqual(g["verdict"], "contradicted")
        self.assertFalse(g["may_say"])
        self.assertIn("found 2", g["details"][0])

    def test_named_quotes_missing_one(self):
        g = claims.gate("All three quotes are saved", [(claims.check_files, {
            "folder": self.td / "q", "names": ["On noticing", "Caught it myself", "open loop"]})])
        self.assertEqual(g["verdict"], "contradicted")

    def test_eight_of_nine_contradicted(self):  # 11:08:53
        s = "Eight of nine phases behind us"
        self.assertEqual(claims.parse_count_claim(s), (8, 9))
        g = claims.gate(s, [(claims.check_build_phase, {"init_file": self.init, "claimed_phase": 8})])
        self.assertEqual(g["verdict"], "contradicted")

    def test_no_evidence_is_unverified(self):
        g = claims.gate("The base agent skeleton is built and running.")
        self.assertEqual(g["verdict"], "unverified")
        self.assertFalse(g["may_say"])

    def test_verified_and_not_a_claim(self):
        g = claims.gate("Two quotes are saved", [(claims.check_files, {"folder": self.td / "q", "count": 2})])
        self.assertTrue(g["may_say"])
        self.assertEqual(claims.gate("How was your morning?")["verdict"], "not_a_claim")
        self.assertTrue(claims.is_claim("265 tests ran and passed"))

    def test_test_output_check(self):
        p = self.td / "out.txt"
        p.write_text("Ran 24 tests in 0.1s\n\nOK\n")
        self.assertEqual(claims.check_test_output(p, 24)[0], "verified")
        self.assertEqual(claims.check_test_output(p, 30)[0], "contradicted")
        p.write_text("Ran 24 tests\n\nFAILED (failures=1)\n")
        self.assertEqual(claims.check_test_output(p)[0], "contradicted")
        self.assertEqual(claims.check_test_output(self.td / "none.txt")[0], "unverified")


# ---------------------------------------------------------------- F2 / F6 action record
class TestActions(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.mkdtemp()
        self.ar = actions.ActionRecord(self.td, StepClock())

    def test_trace_links_action_and_outcome(self):
        a = self.ar.act("file_write", "/x/y.md", "Drayden asked for the ledger")
        self.ar.outcome(a, "ok", "written and re-read", verified=True)
        tr = self.ar.trace(a["seq"])
        self.assertEqual([r["action"] for r in tr], ["action", "outcome"])
        self.assertEqual(tr[1]["of_h"], a["h"])
        self.assertEqual(self.ar.open_actions(), [])

    def test_ok_without_verify_is_recorded_unverified(self):
        a = self.ar.act("save", "quotes", "save three quotes")
        o = self.ar.outcome(a, "ok", "tool said ok")
        self.assertEqual(o["outcome"], "unverified")

    def test_tamper_edit_and_truncate_detected(self):
        for i in range(3):
            self.ar.act("k", f"t{i}", "r")
        p = Path(self.td) / "users" / "iris" / "actions.jsonl"
        lines = p.read_text().splitlines()
        rec = json.loads(lines[1]); rec["target"] = "edited"; lines[1] = json.dumps(rec, sort_keys=True)
        p.write_text("\n".join(lines) + "\n")
        ok, problems = self.ar.verify()
        self.assertFalse(ok)
        self.assertTrue(any("edited" in x for x in problems))
        p.write_text("\n".join(lines[:1]) + "\n")
        ok, problems = self.ar.verify()
        self.assertTrue(any("head" in x for x in problems))

    def test_secret_refused(self):
        with self.assertRaises(ValueError):
            self.ar.act("call", "model", "r", note="XAI_API_KEY=xai-abcdefghijklmnop")
        self.assertEqual(self.ar.chain.records(), [])


# ---------------------------------------------------------------- F26 stall + arrival window
class TestStall(unittest.TestCase):
    def test_one_statement_unknown_cause(self):
        s = stall.IrisStall()
        m = s.statement("s1", "no reply for 30 seconds", ["logged"], "standing by")
        self.assertIn("Cause: unknown", m)
        self.assertIsNone(s.statement("s1", "no reply for 30 seconds", ["logged"], "standing by"))

    def test_reassurance_refused(self):
        with self.assertRaises(ValueError):
            stall.IrisStall().statement("s", "still here", [], "hang tight")

    def test_arrival_window_needs_estimate_and_basis(self):
        s = stall.IrisStall()
        with self.assertRaises(ValueError):
            s.arrival_window("phase 9 build", "tests running", None, None, None)
        m = s.arrival_window("phase 9 build", "tests running", 3, 6, "the last five builds")
        self.assertIn("about 3 to 6 minutes", m)
        self.assertIsNone(s.arrival_window("phase 9 build", "tests running", 3, 6, "the last five builds"))
        self.assertIsNotNone(s.arrival_window("phase 9 build", "writing docs", 1, 2, "the last five builds"))

    def test_estimate_from_history(self):
        self.assertEqual(stall.estimate_from_history([4, 6, 5]), (4, 6))
        self.assertIsNone(stall.estimate_from_history([]))

    def test_rule_text_has_no_banned_phrase(self):
        stall.IrisStall().rule.check_statement(stall.RULE_TEXT.replace("'still working'", ""))


# ---------------------------------------------------------------- F24 discipline, F14/F22 reach, F18 lost calls
class TestOthers(unittest.TestCase):
    def test_discipline_wrapper_names_every_topic(self):
        cd = discipline.make(tempfile.mkdtemp())
        text = ("Also the quotes folder needs the new PDF. Another thing, the Pilot port needs the map app answer. "
                "Oh and the freshness gate wiring is still waiting on me. Also check the overseer sweep schedule "
                "for Monday and the patent tracker entries before the beta revision goes out to testers next week.")
        out = cd.intercept(text, end_of_turn=True)
        self.assertIsNotNone(out)
        self.assertIsNone(cd.intercept(text, end_of_turn=False))
        ev = (Path(cd.store.root) / "context_discipline" / "events.jsonl").read_text()
        self.assertNotIn("quotes folder needs", ev)  # raw text never logged

    def test_survey_counts_only(self):
        turns = [U(0, 5, "short one"), A(6, 7, "ok")]
        r = discipline.survey_recorded(turns)
        self.assertEqual(r["dumps"], 0)
        self.assertNotIn("text", json.dumps(r["rows"]))

    def test_candidates_and_topic_hits_with_fake_finder(self):
        turns = [U(0, 3, "the covenant replacement question matters most today"), A(4, 5, "ok")]
        c = reach.candidates(turns, "call-x")
        self.assertEqual(c[0]["importance"], 0.2)
        self.assertEqual(c[0]["pointer"], "call-x#t1")
        hits = reach.topic_hits(turns, finder=lambda q, n: [{"topic": "covenant", "last_call": "c1"}])
        self.assertEqual(hits[0]["hits"], ["covenant"])

    def test_lost_calls(self):
        td = Path(tempfile.mkdtemp())
        (td / "raw").mkdir()
        (td / "raw" / "call-2026-11-17-01.txt").write_text(
            "# Started\n2026-11-17 1:00:00 AM MST  You: hi\n2026-11-17 1:00:05 AM MST  Bot: hello\n# Ended x\n")
        (td / "raw" / "call-2026-11-17-02.txt").write_text("# Started\n")
        (td / "raw" / "call-2026-11-17-02.variant-1.txt").write_text("")
        (td / "S.md").write_text("## call-2026-11-17-01.txt | x\n")
        (td / "N.md").write_text("- Calls d5ba7416, ccb578aa, baffb8ee (~8:49-8:58 AM): no PC log exists (none).\n")
        self.assertEqual(lost_calls.find_unsummarized(td / "raw", td / "S.md"), ["call-2026-11-17-02.txt"])
        (td / "S.md").write_text("## call-2026-11-17-01.txt | x\n- short log call-2026-11-17-02 covered here\n")
        self.assertEqual(lost_calls.find_unsummarized(td / "raw", td / "S.md"), [])
        self.assertEqual(lost_calls.summary_status(td / "raw", td / "S.md")[0]["status"], "mentioned")
        (td / "S.md").write_text("## call-2026-11-17-03.txt | x\n- Short logs call-2026-11-17-01 through -02 here\n")
        self.assertEqual(lost_calls.find_unsummarized(td / "raw", td / "S.md"), [])
        nl = lost_calls.find_no_log_calls(td / "N.md")
        self.assertEqual(nl[0]["call_ids"], ["d5ba7416", "ccb578aa", "baffb8ee"])
        d = lost_calls.draft_from_log(td / "raw" / "call-2026-11-17-01.txt")
        self.assertEqual((d["turns"], d["ended_line"]), (2, True))
        self.assertFalse(lost_calls.draft_from_log(td / "raw" / "call-2026-11-17-02.txt")["ok"])


# ---------------------------------------------------------------- F45 self score + READ-ONLY real adapters
class TestSelfScoreAndRealData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.turns = ce_recorded.load_recorded_log(CALL06)

    def test_selfscore_fakes_chain_and_trend_idempotent(self):
        td = tempfile.mkdtemp()
        turns = [U(0, 3, "tell me"), A(1, 2, "Phase 8 done.", tags=["update"])]
        r1 = selfscore.score_call(turns, "fake", out_dir=td, clock=StepClock())
        self.assertTrue(r1["chain"]["verify_ok"])
        selfscore.score_call(turns, "fake", out_dir=td, clock=StepClock())
        trend = (Path(td) / "users" / "iris" / "trend.jsonl").read_text().splitlines()
        self.assertEqual(len(trend), 1)

    def test_READONLY_call06_hold(self):
        r = hold.score_holds(self.turns)
        self.assertEqual(r["would_hold"], 5)          # the five tagged unrequested updates
        self.assertEqual(r["would_deliver"], 2)       # the two answers after "status report" (11:14:19)

    def test_READONLY_call06_replay_finds_111853(self):
        r = replay.audit_recorded(self.turns)
        wrong = [x for x in r["rows"] if x["verdict"] == "wrong_turn_replayed"]
        self.assertEqual([x["reply_clock"] for x in wrong], ["11:18:53 AM MST"])
        self.assertEqual(wrong[0]["frozen_clock"], "11:18:42 AM MST")
        ok = [x["reply_clock"] for x in r["rows"] if x["verdict"] == "replayed_frozen_turn"]
        self.assertEqual(ok, ["11:12:28 AM MST"])     # L06-06 win

    def test_READONLY_call06_threads(self):
        r = threads.audit_recorded(self.turns)
        v = {x["reply_clock"]: x["verdict"] for x in r["rows"]}
        self.assertEqual(v["11:22:06 AM MST"], "missed")    # "that's the whole of it"
        self.assertEqual(v["11:22:51 AM MST"], "resumed")   # the praised recovery

    def test_READONLY_selfscore_no_write(self):
        r = selfscore.score_call(self.turns, "call-2026-11-17-06", write=False)
        self.assertEqual(r["summary"]["b1_spoke_inside_user_turn"], 9)
        self.assertNotIn("chain", r)


if __name__ == "__main__":
    unittest.main()
