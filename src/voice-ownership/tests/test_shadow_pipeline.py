"""Shadow pipeline tests (2026-11-28, call bc8fb9dd). Fixtures only for logic; one read-only smoke on the real cache."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

VO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VO))
from shadow_pipeline import fast_lane as FL          # noqa: E402
from shadow_pipeline import shadow_watcher as W      # noqa: E402


def fin(t, text):
    return {"kind": "final", "box_unix_s": t, "text": text,
            "words": [{"word": w, "start": t - 1, "end": t - 0.5} for w in text.split()]}


class TestKeywords(unittest.TestCase):
    def test_stopwords_and_order(self):
        k = FL.keywords("Yeah so we're supposed to be running the shadow packager, okay?")
        self.assertIn("packager", k)
        self.assertEqual(len(k[0]), max(len(w) for w in k))
        self.assertNotIn("yeah", k)
        self.assertNotIn("okay", k)
        self.assertLessEqual(len(k), FL.MAX_KEYWORDS)

    def test_empty(self):
        self.assertEqual(FL.keywords("uh um yeah"), [])
        self.assertEqual(FL.search("uh um yeah").miss_reason, "no_keywords")

    def test_single_short_keyword_is_miss(self):
        self.assertEqual(FL.search("I hit the share").miss_reason, "single_short_keyword")


class TestFastLaneSearch(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        seg = Path(self.d.name) / "seg-0001.log"
        seg.write_text("#### HC id=abc12345 kind=relay ####\n"
                       "2026-11-28 11:00:00 AM MST  Drayden: the packager should keep where we are\n"
                       "2026-11-28 11:01:00 AM MST  Iris: packager noted\n"
                       "2026-11-28 11:02:00 AM MST  Drayden: the packager should keep where we are\n")

    def tearDown(self):
        self.d.cleanup()

    def test_hits_rank_dedupe_and_render(self):
        r = FL.search("the packager should keep where we are going", segdir=Path(self.d.name))
        self.assertIsNone(r.miss_reason)
        self.assertEqual(len(r.hits), 1)                 # identical line shown once; single-word line excluded
        self.assertEqual(r.hits[0]["time_mst"], "2026-11-28 11:00:00 AM MST")
        txt = FL.render(r)
        self.assertIn("packager should keep", txt)
        self.assertLessEqual(len(txt) // 4, FL.SECTION_CAP_TOKENS)

    def test_no_hits(self):
        r = FL.search("zebra quantum marmalade", segdir=Path(self.d.name))
        self.assertEqual(r.miss_reason, "no_hits")
        self.assertEqual(FL.render(r), "")


class TestTurnSegmentation(unittest.TestCase):
    def test_gap_closes_turn_and_open_tail_waits(self):
        now = 100.0
        f = [fin(10, "first part"), fin(12, "second part"), {"kind": "final", "box_unix_s": 14, "text": "", "words": []},
             fin(30, "new turn here"), fin(99, "still talking")]
        t = W.segment_turns(f, [], 0, now)
        self.assertEqual([x["text"] for x in t], ["first part second part", "new turn here"])
        self.assertEqual(t[0]["closed_by"], "gap")
        t2 = W.segment_turns(f, [], 0, now, flush=True)
        self.assertEqual(t2[-1]["closed_by"], "flush")

    def test_iris_speaking_closes_turn(self):
        f = [fin(10, "hello there friend"), fin(11, "more words")]
        t = W.segment_turns(f, [fin(11.5, "Iris answer")], 0, 12.0)
        self.assertEqual(len(t), 1)
        self.assertEqual(t[0]["closed_by"], "iris_spoke")

    def test_after_skips_processed(self):
        f = [fin(10, "a b c"), fin(30, "d e f"), {"kind": "final", "box_unix_s": 33, "text": "", "words": []}]
        t = W.segment_turns(f, [], 10, 100)
        self.assertEqual([x["text"] for x in t], ["d e f"])


class TestShadowPacket(unittest.TestCase):
    def sources(self, wwa="WWA line\n" * 10):
        return {"identity_core": "# Iris\nI am Iris.\n", "guardrails": "GUARDRAILS verbatim\n", "pinned": "p1\np2",
                "epicenter": "e1", "recent_turns": "Drayden: hi\nIris: hi", "where_we_are": wwa,
                "present_shape": "", "rolling_summary": ""}

    def test_cap_flags_and_no_transport(self):
        lev = W.LV.baseline()
        pkt, rep = W.build_shadow_packet("tell me about the packager", sources=self.sources(), levers=lev,
                                         segdir=Path(tempfile.mkdtemp()))
        self.assertLessEqual(rep["packet_tokens"], rep["cap_tokens"])
        self.assertTrue(rep["monitor"]["guardrails_ok"])
        self.assertIn("packet_sha256", rep)
        self.assertTrue(W.SHADOW_ONLY)
        src = Path(W.__file__).read_text()
        self.assertNotIn("from adapter", src)               # no transport is imported
        self.assertNotIn("18931", src)                       # never the Qwen llama-server

    def test_small_cap_keeps_where_we_are(self):
        """The packager now reserves where_we_are (source-order head) under a tight cap
        instead of dropping it first. Locked slices still fit; the packet stays under cap."""
        lev = W.LV.baseline()
        lev["total_cap_tokens"] = 200
        pkt, rep = W.build_shadow_packet("hello there", sources=self.sources("WWA head first\n" + "long " * 400), levers=lev,
                                         segdir=Path(tempfile.mkdtemp()))
        self.assertTrue(rep["monitor"]["where_we_are_present"])
        self.assertNotIn("where_we_are_dropped", rep["monitor"]["flags"])
        self.assertLessEqual(rep["packet_tokens"], rep["cap_tokens"])
        w = next(p for p in pkt.pieces if p.name == "where_we_are")
        self.assertIn("WWA head first", w.text)
        # cap_report is folded into the shadow monitor (not a second log)
        self.assertIn("cap_report", rep["monitor"])


class TestRealCacheSmoke(unittest.TestCase):
    @unittest.skipUnless(Path("/workspace/iris/hot_cache/segments").is_dir(), "no hot cache")
    def test_real_search_fast(self):
        t = time.perf_counter()
        r = FL.search("context packager shadow regularity confidence")
        self.assertLess(time.perf_counter() - t, 2.0)
        self.assertIn(r.miss_reason, (None, "no_hits"))


class TestReview(unittest.TestCase):
    def test_summarize(self):
        from shadow_pipeline import review
        rows = [{"turn_id": "x#raw_asr#1", "input_source": "raw_asr", "unix": 0, "packet_tokens": 10, "cap_tokens": 20,
                 "monitor": {"flags": ["where_we_are_dropped"], "within_cap": True, "where_we_are_present": False},
                 "fast_lane": {"keywords": ["a"], "hits": [], "search_ms": 1}, "timing_ms": {"total": 2},
                 "sections": {"pinned": {"tokens": 3}}, "used_live": False, "transport": None}]
        s = review.summarize(rows)
        self.assertEqual(s["turns"], 1)
        self.assertFalse(s["used_live_any"])
        self.assertEqual(s["by_source"]["raw_asr"]["flags"]["where_we_are_dropped"], 1)


if __name__ == "__main__":
    unittest.main()
