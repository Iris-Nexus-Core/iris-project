"""Hot cache tests (2026-11-28): append-only, pointer addressing, dedupe, rolling, search. Runs in a temp root; never touches the live cache."""
import importlib.util, os, subprocess, sys, tempfile, unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "hot_cache" / "hot_cache.py"


def load(root, iris):
    os.environ["HOT_CACHE_ROOT"] = str(root); os.environ["HOT_CACHE_IRIS"] = str(iris)
    os.environ.pop("HOT_CACHE_DISABLE", None)
    sp = importlib.util.spec_from_file_location("hc_test_mod", SRC); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
    return m


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.root = Path(self.d.name) / "hot_cache"; self.iris = Path(self.d.name)
        self.m = load(self.root, self.iris)
    def tearDown(self):
        self.d.cleanup()
        for k in ("HOT_CACHE_ROOT", "HOT_CACHE_IRIS", "HOT_CACHE_DISABLE"):
            os.environ.pop(k, None)
    def test_append_pointer_and_dedupe(self):
        body = b"2026-11-28 11:44:53 AM MST  Drayden: go with my intuition\n"
        p, new = self.m.append_record("abcd1234", "relay", body, start="s", end="e")
        self.assertTrue(new)
        self.assertEqual(self.m.read_record(p), body)
        p2, new2 = self.m.append_record("abcd1234", "relay", body)
        self.assertFalse(new2); self.assertEqual(p2["off"], p["off"])
        self.assertEqual(len(self.m.load_ptrs()), 1)
    def test_append_only_and_no_trailing_newline(self):
        a, _ = self.m.append_record("a", "k", b"one")
        before = (self.root / "segments" / a["seg"]).read_bytes()
        b, _ = self.m.append_record("b", "k", b"two\n")
        after = (self.root / "segments" / b["seg"]).read_bytes()
        self.assertTrue(after.startswith(before))
        self.assertEqual(self.m.read_record(a), b"one\n"); self.assertEqual(self.m.read_record(b), b"two\n")
    def test_roll_and_closed_segment_readonly(self):
        self.m.SEG_MAX = 300
        ps = [self.m.append_record(f"id{i}", "k", (f"line {i} " + "x" * 150).encode())[0] for i in range(4)]
        self.assertGreater(len({p["seg"] for p in ps}), 1)
        first = self.root / "segments" / ps[0]["seg"]
        self.assertEqual(first.stat().st_mode & 0o222, 0)
        for p in ps:
            self.assertTrue(self.m.read_record(p).startswith(b"line "))
    def test_disabled_is_noop(self):
        os.environ["HOT_CACHE_DISABLE"] = "1"
        self.assertEqual(self.m.append_record("a", "k", b"x"), ({}, False))
        self.assertFalse((self.root / "pointers.jsonl").exists())
    def test_find_and_recall_via_cli(self):
        self.m.append_record("aaaa1111", "relay", b"2026-11-28 1:00:00 PM MST  Drayden: trust my intuition on the cortex\n", start="2026-11-28 1:00:00 PM MST")
        self.m.append_record("bbbb2222", "relay", b"2026-11-27 1:00:00 PM MST  Iris: unrelated cortex line\n", start="2026-11-27 1:00:00 PM MST")
        env = dict(os.environ)
        out = subprocess.run([sys.executable, str(SRC), "find", "--one-pass", "intuition", "cortex"], capture_output=True, text=True, env=env).stdout
        self.assertIn("aaaa1111", out); self.assertNotIn("bbbb2222", out)
        out = subprocess.run([sys.executable, str(SRC), "recall", "intuition", "cortex"], capture_output=True, text=True, env=env).stdout
        self.assertTrue(out.index("aaaa1111") < out.index("bbbb2222"))
        out = subprocess.run([sys.executable, str(SRC), "show", "aaaa", "-g", "intuition"], capture_output=True, text=True, env=env).stdout
        self.assertIn("trust my intuition", out)
        self.assertEqual(subprocess.run([sys.executable, str(SRC), "verify"], capture_output=True, text=True, env=env).returncode, 0)


    def _seed_two_pass(self):
        """A small corpus: a tight 12-pick cap cluster, plus 'cap'/'pick' distractors and a loaded-word line."""
        self.m.append_record(
            "aaaa1111", "relay",
            b"2026-11-28 3:00:00 PM MST  Drayden: the 12-pick cap needs a reason on the qwen side\n",
            start="2026-11-28 3:00:00 PM MST",
        )
        self.m.append_record(
            "aaaa1111", "raw-final",
            b"2026-11-28 3:01:00 PM MST  Iris: every 12-pick cap pick needs a reason, and one recent turn\n",
            start="2026-11-28 3:01:00 PM MST",
        )
        self.m.append_record(
            "cccc3333", "relay",
            b"2026-11-27 3:00:00 PM MST  Iris: the 12-pick cap is on the Qwen side now\n",
            start="2026-11-27 3:00:00 PM MST",
        )
        self.m.append_record(
            "dddd4444", "relay",
            b"2026-11-20 1:00:00 PM MST  Iris: the bottle cap came off the water\n",
            start="2026-11-20 1:00:00 PM MST",
        )
        self.m.append_record(
            "eeee5555", "relay",
            b"2026-11-19 1:00:00 PM MST  Drayden: pick a color for the card\n",
            start="2026-11-19 1:00:00 PM MST",
        )
        self.m.append_record(
            "ffff6666", "relay",
            b"2026-11-18 1:00:00 PM MST  Iris: I trust your autonomy, it landed, we decided\n",
            start="2026-11-18 1:00:00 PM MST",
        )

    def test_topic_terms_strip_loaded_words(self):
        loaded = self.m.loaded_set({"loaded_words": self.m.LOADED_DEFAULT})
        terms = self.m.topic_terms("trust autonomy 12-pick cap decided landed".split(), loaded)
        self.assertEqual(terms, ["12-pick", "cap"])
        self.assertNotIn("trust", terms)
        self.assertNotIn("autonomy", terms)
        self.assertNotIn("decided", terms)
        self.assertNotIn("landed", terms)

    def test_find2_two_pass_tightens_and_prints_queries(self):
        self._seed_two_pass()
        env = dict(os.environ)
        cp = subprocess.run(
            [sys.executable, str(SRC), "find2", "trust", "autonomy", "12-pick", "cap", "decided", "-n", "10"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        out = cp.stdout
        self.assertIn("# pass 1 (OR, loaded words stripped):", out)
        self.assertIn("12-pick", out.splitlines()[0])
        self.assertIn("cap", out.splitlines()[0])
        self.assertNotIn("trust", out.splitlines()[0].lower())
        self.assertNotIn("autonomy", out.splitlines()[0].lower())
        self.assertIn("# pass 2 (AND):", out)
        # tight cluster is in; bottle-cap distractor is not (AND of distinctive terms)
        self.assertIn("aaaa1111", out)
        self.assertIn("reason", out)  # from the cluster, and likely a pass-2 term
        self.assertNotIn("bottle cap", out)
        self.assertNotIn("ffff6666", out)  # loaded-words-only line
        self.assertNotIn("pick a color", out)

    def test_find_defaults_to_two_pass_and_one_pass_flag(self):
        self._seed_two_pass()
        env = dict(os.environ)
        # default find is two-pass (OR then AND): query headers appear
        out = subprocess.run(
            [sys.executable, str(SRC), "find", "12-pick", "cap", "-n", "10"],
            capture_output=True, text=True, env=env,
        ).stdout
        self.assertTrue(out.startswith("# pass 1"), out[:200])
        # --one-pass is the old exact AND: no query headers, only lines with both words
        out = subprocess.run(
            [sys.executable, str(SRC), "find", "--one-pass", "12-pick", "cap", "-n", "10"],
            capture_output=True, text=True, env=env,
        ).stdout
        self.assertFalse(out.startswith("# pass 1"), out[:200])
        self.assertIn("aaaa1111", out)
        self.assertNotIn("bottle cap", out)
        self.assertNotIn("pick a color", out)

    def test_two_pass_fallback_and_toggle(self):
        # one unique line: pass 2 AND of extra distinctive terms may collapse, still returns the line
        self.m.append_record(
            "abab1212", "relay",
            b"2026-11-28 2:00:00 PM MST  Drayden: qwen intuition after-processor\n",
            start="2026-11-28 2:00:00 PM MST",
        )
        res = self.m.two_pass_search(["qwen", "intuition"])
        self.assertEqual(res["pass1_query"], ["qwen", "intuition"])
        self.assertGreaterEqual(res["pass1_count"], 1)
        self.assertTrue(res["hits"])
        self.assertIn("qwen intuition", res["hits"][0]["text"].lower())
        # toggle off: find defaults to one-pass
        env = dict(os.environ)
        env["HOT_CACHE_TWO_PASS"] = "0"
        out = subprocess.run(
            [sys.executable, str(SRC), "find", "qwen", "intuition"],
            capture_output=True, text=True, env=env,
        ).stdout
        self.assertFalse(out.startswith("# pass 1"), out[:200])
        self.assertIn("abab1212", out)
        # find2 still two-passes when the toggle is off
        out = subprocess.run(
            [sys.executable, str(SRC), "find2", "qwen", "intuition"],
            capture_output=True, text=True, env=env,
        ).stdout
        self.assertTrue(out.startswith("# pass 1"), out[:200])

    def test_memory_search_conversation_path_uses_find2(self):
        """memory_search.hot_cache_first is the conversation/transcript path; fact find() is untouched."""
        src = Path(__file__).resolve().parents[1] / "jobs" / "continuity" / "memory_search.py"
        body = src.read_text(encoding="utf-8")
        # only the transcript prelude should call find2; the fact-lookup find() must stay as rank()
        start = body.index("def _hot_cache_two_pass_enabled")
        end = body.index("if __name__", start)
        prelude = body[start:end]
        self.assertIn('"find2"', prelude)
        self.assertIn("HOT_CACHE_TWO_PASS", prelude)
        # fact path unchanged
        self.assertIn("def find(query: str, n=8, now_call=None, now_time=None, docs=None, index=None)", body)
        self.assertIn("return rank(query, docs=docs, index=index, k=n, now_call=now_call, now_time=now_time)", body)
        # live call through the prelude, pointed at this temp cache
        self._seed_two_pass()
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jobs" / "continuity"))
        import importlib
        if "memory_search" in sys.modules:
            importlib.reload(sys.modules["memory_search"])
        import memory_search as ms
        block = ms.hot_cache_first("trust autonomy 12-pick cap")
        self.assertIn("pass 1", block)
        self.assertIn("aaaa1111", block)
        self.assertIn("HOT CACHE", block)
        # reversible: env off uses recall, not find2
        os.environ["HOT_CACHE_TWO_PASS"] = "0"
        try:
            block = ms.hot_cache_first("12-pick cap")
        finally:
            os.environ.pop("HOT_CACHE_TWO_PASS", None)
        # recall output has no pass-1 header
        if block:
            self.assertNotIn("# pass 1", block)

    def _seed_split_vocab(self):
        """Split case: qwen and intuition on nearby lines, never the same line, plus newer distractors."""
        self.m.append_record(
            "ssss1111", "relay",
            b"2026-11-28 11:43:40 AM MST  Iris: Starting phase one with Qwen in the after-processor\n"
            b"2026-11-28 11:44:53 AM MST  Drayden: go with my intuition\n"
            b"2026-11-28 11:45:53 AM MST  Iris: I will update the design doc\n",
            start="2026-11-28 11:43:40 AM MST",
        )
        self.m.append_record(
            "nnnn2222", "relay",
            b"2026-11-28 3:00:00 PM MST  Iris: Qwen is running the replay now\n",
            start="2026-11-28 3:00:00 PM MST",
        )
        self.m.append_record(
            "nnnn3333", "relay",
            b"2026-11-28 3:01:00 PM MST  Drayden: trust my intuition on dinner\n",
            start="2026-11-28 3:01:00 PM MST",
        )

    def _cfg(self, **kw):
        cfg = self.m.two_pass_config()
        cfg.update(kw)
        return cfg

    def test_split_vocab_fallback_ranks_nearby_when_no_cooccurrence(self):
        """Neighbor-window rank applies only on the pass-2 fallback (terms never share a line)."""
        self._seed_split_vocab()
        on = self.m.two_pass_search(["qwen", "intuition"], n=10, cfg=self._cfg(split_vocab_fallback=True))
        self.assertTrue(on["fallback"])
        self.assertTrue(on["split_vocab_ranked"])
        self.assertEqual(on["pass2_count"], 0)
        texts = [h["text"].lower() for h in on["hits"]]
        # The 11:44:53 intuition line (qwen is on a neighbor, not on the line) surfaces near the top.
        target_i = next(i for i, t in enumerate(texts) if "go with my intuition" in t)
        self.assertLessEqual(target_i, 1, texts)
        self.assertIn("ssss1111", (on["hits"][target_i]["p"] or {}).get("id", ""))
        # The neighboring Qwen line also has a full window and ranks at or next to it.
        neighbor_i = next(i for i, t in enumerate(texts) if "starting phase one with qwen" in t)
        self.assertLessEqual(neighbor_i, 1, texts)
        # Afternoon single-term distractors have a smaller window and sit below the pair.
        later = next(i for i, t in enumerate(texts) if "running the replay" in t or "intuition on dinner" in t)
        self.assertGreater(later, max(target_i, neighbor_i), texts)
        # Toggle off restores the old pass-1 ranking (on-line count, then newest).
        off = self.m.two_pass_search(["qwen", "intuition"], n=10, cfg=self._cfg(split_vocab_fallback=False))
        self.assertTrue(off["fallback"])
        self.assertFalse(off["split_vocab_ranked"])
        off_texts = [h["text"].lower() for h in off["hits"]]
        off_target = next(i for i, t in enumerate(off_texts) if "go with my intuition" in t)
        # Newest-first with n=1: the 3:01 dinner line outranks the morning target.
        self.assertGreater(off_target, 0, off_texts)
        self.assertIn("intuition on dinner", off_texts[0])

    def test_split_vocab_single_word_unchanged(self):
        """Single-word searches do not use neighbor-window ranking; top hits stay identical."""
        self._seed_split_vocab()
        self.m.append_record(
            "xxxx7777", "relay",
            b"2026-11-28 4:00:00 PM MST  Iris: the cortex scores the packager\n",
            start="2026-11-28 4:00:00 PM MST",
        )
        on = self.m.two_pass_search(["qwen"], n=10, cfg=self._cfg(split_vocab_fallback=True))
        off = self.m.two_pass_search(["qwen"], n=10, cfg=self._cfg(split_vocab_fallback=False))
        self.assertFalse(on["split_vocab_ranked"])
        self.assertFalse(off["split_vocab_ranked"])
        self.assertEqual([h["text"] for h in on["hits"]], [h["text"] for h in off["hits"]])
        on2 = self.m.two_pass_search(["cortex"], n=10, cfg=self._cfg(split_vocab_fallback=True))
        off2 = self.m.two_pass_search(["cortex"], n=10, cfg=self._cfg(split_vocab_fallback=False))
        self.assertFalse(on2["split_vocab_ranked"])
        self.assertEqual([h["text"] for h in on2["hits"]], [h["text"] for h in off2["hits"]])
        self.assertTrue(any("cortex scores" in h["text"].lower() for h in on2["hits"]))

    def test_split_vocab_cooccurring_multiword_unchanged(self):
        """When terms already share a line, pass-2 AND ranking is unchanged."""
        self._seed_split_vocab()
        self.m.append_record(
            "cccc4444", "relay",
            b"2026-11-28 3:02:00 PM MST  Drayden: the 12-pick cap needs a reason on the qwen side\n"
            b"2026-11-28 3:02:20 PM MST  Iris: leftover nearby chatter\n",
            start="2026-11-28 3:02:00 PM MST",
        )
        self.m.append_record(
            "cccc5555", "relay",
            b"2026-11-28 2:00:00 PM MST  Iris: the bottle cap came off the water\n",
            start="2026-11-28 2:00:00 PM MST",
        )
        on = self.m.two_pass_search(["12-pick", "cap"], n=10, cfg=self._cfg(split_vocab_fallback=True))
        off = self.m.two_pass_search(["12-pick", "cap"], n=10, cfg=self._cfg(split_vocab_fallback=False))
        self.assertFalse(on["fallback"])
        self.assertFalse(off["fallback"])
        self.assertFalse(on["split_vocab_ranked"])
        self.assertFalse(off["split_vocab_ranked"])
        self.assertGreaterEqual(on["pass2_count"], 1)
        self.assertEqual([h["text"] for h in on["hits"]], [h["text"] for h in off["hits"]])
        self.assertIn("cccc4444", (on["hits"][0]["p"] or {}).get("id", ""))
        self.assertIn("12-pick cap", on["hits"][0]["text"].lower())
        self.assertFalse(any("bottle cap" in h["text"].lower() for h in on["hits"]))




if __name__ == "__main__":
    unittest.main()
