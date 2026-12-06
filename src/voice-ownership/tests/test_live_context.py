"""Tests for context_packager.live_context and the fast-lane stop list (2026-12-01). Fixtures only."""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

VO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VO))
from context_packager import live_context as LC      # noqa: E402
from shadow_pipeline import fast_lane as FL          # noqa: E402

T0 = datetime(2026, 11, 28, 23, 0, 0, tzinfo=LC.TZ).timestamp()


def S(dt, who, text):
    return LC.Speech(T0 + dt, who, text)


class TailTests(unittest.TestCase):
    def test_tail_window_and_exclusion(self):
        sp = [S(-300, "Drayden", "way too old line here"), S(-100, "Drayden", "inside the window about cortex"),
              S(-10, "Iris", "iris said something recently"), S(0, "Drayden", "this is the ask itself")]
        txt = LC.live_tail_text(sp, T0)
        self.assertIn("inside the window", txt)
        self.assertIn("iris said", txt)
        self.assertNotIn("way too old", txt)
        self.assertNotIn("the ask itself", txt)
        self.assertTrue(txt.startswith("[live tail"))

    def test_tail_empty(self):
        self.assertEqual(LC.live_tail_text([S(-500, "Drayden", "old")], T0), "")

    def test_tail_cap(self):
        sp = [S(-110 + i, "Drayden" if i % 2 else "Iris", ("term " if i % 2 else "word ") * 60 + str(i)) for i in range(100)]   # distinct text: identical lines are now (correctly) dropped as echo
        txt = LC.live_tail_text(sp, T0, {"tail_cap_tokens": 120})
        from context_packager import est_tokens
        self.assertLessEqual(est_tokens(txt), 125)
        self.assertIn("99", txt)          # newest kept

    def test_echo_dropped(self):
        sp = [S(-30, "Iris", "the epicenter holds twenty entries for every call"),
              S(-29, "Drayden", "the epicenter holds twenty entries for every call"),
              S(-20, "Drayden", "completely different question about baseline drift")]
        out = LC.drop_echo(sp)
        self.assertEqual([s.who for s in out], ["Iris", "Drayden"])


class EchoGuardTests(unittest.TestCase):
    def test_fuzzy_echo_in_playback_window(self):
        from context_packager import echo_guard as EG
        wins = [(T0 - 8, T0 - 2, "Want me to start on them after this call or keep testing for now")]
        self.assertTrue(EG.is_echo(T0 - 3, "Wanting to start under after this call or keep the testing pronoun", [], wins))
        self.assertFalse(EG.is_echo(T0 - 3, "Go ahead and fix both of those", [], wins))     # his own words
        self.assertFalse(EG.is_echo(T0 + 30, "Wanting to start under after this call", [], wins))   # outside the window

    def test_main_thread_label(self):
        mt = ">>> MAIN THREAD (open since x; last carried 2026-11-28 11:49 PM MST at close-out of 77659293)\nMain thread: a"
        out = LC.label_main_thread(mt, T0 + 3 * 86400)
        self.assertTrue(out.startswith("[CARRIED FORWARD") and "2026-11-28 11:49 PM MST" in out and "NOT current" in out)


class CallTests(unittest.TestCase):
    def test_current_call_older_than_tail(self):
        sp = [S(-900, "Drayden", "before this call started"), S(-500, "Drayden", "call turn one cortex"),
              S(-300, "Iris", "call turn two reply"), S(-60, "Drayden", "inside live tail only")]
        txt = LC.current_call_text(sp, T0, T0 - 600)
        self.assertIn("call turn one", txt)
        self.assertIn("call turn two", txt)
        self.assertNotIn("before this call", txt)
        self.assertNotIn("inside live tail", txt)

    def test_prev_call_continuity_only_for_young_call(self):
        young = [S(-200, "Drayden", "first words of new call")]
        prev = "Drayden 10:00:00 PM old call line"
        self.assertIn("prev-call Drayden 10:00:00 PM old call line", LC.current_call_text(young, T0, T0 - 300, prev))
        old = [S(-1000 + i * 30, "Drayden", "long call line %d" % i) for i in range(25)]
        self.assertNotIn("prev-call", LC.current_call_text(old, T0, T0 - 1100, prev))


class RawLogTests(unittest.TestCase):
    def test_ingest_once_and_trim(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            mic, iris = d / "m.jsonl", d / "i.jsonl"
            rows = [{"kind": "partial", "box_unix_s": T0, "text": "skip"},
                    {"kind": "final", "box_unix_s": T0 + 1, "text": "hello there"},
                    {"kind": "final", "box_unix_s": T0 + 2, "text": "  "}]
            mic.write_text("".join(json.dumps(r) + "\n" for r in rows))
            iris.write_text(json.dumps({"kind": "final", "box_unix_s": T0 + 3, "text": "iris reply"}) + "\n")
            log = LC.RawSpeechLog(d / "raw.jsonl")
            self.assertEqual(log.ingest(mic, iris), 2)
            self.assertEqual(log.ingest(mic, iris), 0)
            # a fresh instance resumes from the file, no duplicates
            log2 = LC.RawSpeechLog(d / "raw.jsonl")
            self.assertEqual(log2.ingest(mic, iris), 0)
            self.assertEqual([s.who for s in log2.lines(0, 9e12)], ["Drayden", "Iris"])
            log2.trim(T0 + 6 * 3600 + 2.5)
            self.assertEqual([s.text for s in log2.lines(0, 9e12)], ["iris reply"])


class EpicenterTests(unittest.TestCase):
    EPI = ("# epicenter updated 2026-11-28 23:00\n"
           'Ep1-01 Drayden 10:50:00 PM [relay t1 imp:3] "[see anchor]" <live-c#abc123 h=1>\n'
           'Ep1-02 Iris 10:51:00 PM [reply t1 imp:2] "short" <live-c#def h=1>\n')

    def items(self):
        return [{"t": T0 - 600 - 0, "who": "Drayden", "text": "the full anchored request text", "entry_id": "abc123",
                 "thread": "t1", "kind": "relay"},
                {"t": T0 - 300, "who": "Drayden", "text": "a newer relay", "entry_id": "x9", "thread": "t2", "kind": "relay"},
                {"t": T0 - 200, "who": "Iris", "text": "a newer reply", "entry_id": "x10", "thread": "t2", "kind": "reply"},
                {"t": T0 + 5, "who": "Drayden", "text": "future relay", "entry_id": "z", "thread": "t3", "kind": "relay"}]

    def test_stub_resolved_and_fresh_appended(self):
        out = LC.resolve_epicenter(self.EPI, self.items(), T0)
        self.assertNotIn("[see anchor]", out)
        self.assertIn("the full anchored request text", out)
        self.assertIn("a newer relay", out)
        self.assertIn('spoken "a newer reply"', out)
        self.assertNotIn("future relay", out)
        self.assertIn("Ep-live-01", out)

    def test_exclude_trigger_item(self):
        out = LC.resolve_epicenter(self.EPI, self.items(), T0, exclude_from=T0 - 300)
        self.assertNotIn("a newer relay", out)

    def test_unresolvable_stub_left_alone(self):
        out = LC.resolve_epicenter(self.EPI, [], T0)
        self.assertIn("[see anchor]", out)

    def test_max_entries(self):
        many = [{"t": T0 - 500 + i, "who": "Drayden", "text": "r%d" % i, "entry_id": "e%d" % i, "thread": "t", "kind": "relay"}
                for i in range(40)]
        out = LC.resolve_epicenter(self.EPI, many, T0)
        self.assertLessEqual(len([l for l in out.splitlines() if l.startswith("Ep")]), 20)


class FastLaneStopListTests(unittest.TestCase):
    def test_generic_and_asr_fixes(self):
        kws = FL.keywords("so none of these systems are working are they")
        self.assertFalse(set(kws) & set(FL.GENERIC))
        self.assertEqual(FL.keywords("the rock thing"), FL.keywords("the grok thing")) if "rock" in FL.ASR_FIXES else None

    def test_asr_fix_map_loaded(self):
        self.assertEqual(FL.ASR_FIXES.get("rock"), "grok")
        self.assertTrue(len(FL.COMMON) > 100 and len(FL.GENERIC) > 100)


if __name__ == "__main__":
    unittest.main()
