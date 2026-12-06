#!/usr/bin/env python3
"""Cognitive-architecture module (jobs/cognitive-arch/): Findings 1 (ACT-R base-level activation),
3 (spreading activation) and 7 (prediction error), approved by Drayden on voice call 8d6121ae,
2026-11-24 about 10:00 PM MST. Shipped behind config/cognitive_arch.json, default OFF.
Hermetic: the live ai-memory is only read (parity check) and a temp CONTINUITY_ROOT is used for
the no-write check. Run: python3 /workspace/iris/tests/test_cognitive_arch.py -v"""
import hashlib, json, math, os, random, subprocess, sys, tempfile, unittest
from datetime import datetime, timedelta
from pathlib import Path

import importlib.util as _ilu  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
MOD = PROJECT_ROOT / "jobs" / "cognitive-arch"
CONT = PROJECT_ROOT / "jobs" / "continuity"
sys.path.insert(0, str(MOD))
import activation as act  # noqa: E402
import surprise as sur  # noqa: E402
import cognitive_arch_toggle as tog  # noqa: E402
import adapter  # noqa: E402

AT = datetime(2026, 11, 24, 22, 0, tzinfo=datetime.now().astimezone().tzinfo)


def rows_every(hours, n):
    """Synthetic MANIFEST rows: n calls, one every `hours` hours, ending at AT."""
    return [{"name": f"call-x-{i:02d}.txt", "start": AT - timedelta(hours=hours * (i + 1))} for i in range(n)]


def entry(id_, at, imp=0.3, imp_at=None, **kw):
    e = {"id": id_, "topic": kw.pop("topic", id_), "text": kw.pop("text", id_), "gist": kw.pop("gist", id_),
         "call": None, "call_id": kw.pop("call_id", None), "at": at.isoformat(), "importance": imp,
         "importance_at": (imp_at or at).isoformat(), "importance_by": "test", "importance_note": None, "pointer": None}
    e.update(kw)
    return e


class EnvGuard(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("COGNITIVE_ARCH_ENABLED", "COGNITIVE_ARCH_CONFIG")}
        for k in self._env:
            os.environ.pop(k, None)
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def cfg(self, **flags):
        p = Path(self.tmp.name) / "cognitive_arch.json"
        p.write_text(json.dumps({"cognitive_arch": flags}))
        os.environ["COGNITIVE_ARCH_CONFIG"] = str(p)
        return p


class Toggle(EnvGuard):
    def test_shipped_config_is_off(self):
        d = json.loads((PROJECT_ROOT / "config" / "cognitive_arch.json").read_text())["cognitive_arch"]
        self.assertEqual(d, {"enabled": False, "base_level_activation": False,
                             "spreading_activation": False, "prediction_error": False})
        self.assertFalse(tog.master_enabled())
        for f in tog.FINDINGS:
            self.assertFalse(tog.finding_enabled(f))

    def test_missing_or_bad_config_fails_closed(self):
        os.environ["COGNITIVE_ARCH_CONFIG"] = str(Path(self.tmp.name) / "nope.json")
        self.assertFalse(tog.master_enabled())
        p = Path(self.tmp.name) / "bad.json"; p.write_text("{not json")
        os.environ["COGNITIVE_ARCH_CONFIG"] = str(p)
        self.assertFalse(tog.finding_enabled("prediction_error"))

    def test_finding_needs_master_and_own_flag(self):
        self.cfg(enabled=False, base_level_activation=True)
        self.assertFalse(tog.finding_enabled("base_level_activation"))
        self.cfg(enabled=True, base_level_activation=True)
        self.assertTrue(tog.finding_enabled("base_level_activation"))
        self.assertFalse(tog.finding_enabled("spreading_activation"))

    def test_env_override_master(self):
        self.cfg(enabled=True, prediction_error=True)
        os.environ["COGNITIVE_ARCH_ENABLED"] = "0"
        self.assertFalse(tog.finding_enabled("prediction_error"))
        self.cfg(enabled=False, prediction_error=True)
        os.environ["COGNITIVE_ARCH_ENABLED"] = "1"
        self.assertTrue(tog.finding_enabled("prediction_error"))

    def test_unknown_finding_rejected(self):
        with self.assertRaises(ValueError):
            tog.finding_enabled("global_workspace")   # deferred, not built


class ParityWithExisting(unittest.TestCase):
    """The activation method reproduces memory_weight.assess() for single-use memories."""

    def test_constants_mirror_memory_weight(self):
        mw = adapter.mw()
        for k in ("CALL_SCALE", "DAY_SCALE", "HALF_LIFE_DAYS", "HIGH", "MID", "IMPORTANCE_GAIN"):
            self.assertEqual(getattr(act, k), getattr(mw, k), k)
        self.assertEqual(act.LABELS, mw.LABELS)

    def test_single_use_matches_existing_for_any_decay(self):
        mw = adapter.mw(); rnd = random.Random(7); rows = rows_every(20, 60)
        for n in range(200):
            at = AT - timedelta(days=rnd.uniform(0, 120))
            e = entry(f"m{n}", at, imp=rnd.random(), imp_at=at + timedelta(days=rnd.uniform(0, 5)))
            old = mw.assess(e, rows, AT)
            for d in (0.3, 0.5, 1.0):
                new = act.assess_activation(adapter.use_distances(e, rows, AT), adapter.i_eff(e, AT), d=d,
                                            use_threshold=False)
                self.assertAlmostEqual(new["D_eff"], old["D"], places=2)
                self.assertEqual(new["steps"], old["steps"])
                self.assertAlmostEqual(new["weight"], old["weight"], places=2)

    def test_live_store_parity_read_only(self):
        mw = adapter.mw(); c = adapter.cc()
        es = mw.load()["entries"]; rows = c.finals()
        for r in adapter.compare_weights(es, rows, AT, use_threshold=False):
            self.assertEqual(r["new"]["steps"], r["old"]["steps"], r["id"])
            self.assertAlmostEqual(r["new"]["weight"], r["old"]["weight"], places=2)

    def test_live_assess_off_is_exactly_existing(self):
        os.environ.pop("COGNITIVE_ARCH_ENABLED", None)
        mw = adapter.mw(); rows = rows_every(10, 30)
        e = entry("x", AT - timedelta(days=9), imp=0.5, anchors=[(AT - timedelta(hours=1)).isoformat()])
        self.assertEqual(adapter.live_assess(e, rows, AT, S=5.0), mw.assess(e, rows, AT))


class BaseLevel(unittest.TestCase):
    def test_recency_raises_activation_smoothly(self):
        xs = [i / 10 for i in range(0, 400)]
        bs = [act.base_level([x]) for x in xs]
        self.assertTrue(all(a > b for a, b in zip(bs, bs[1:])))           # strictly decreasing
        jumps = [a - b for a, b in zip(bs, bs[1:])]
        self.assertLess(max(jumps), 0.06)                                  # no cliff

    def test_frequency_raises_activation(self):
        self.assertGreater(act.base_level([5, 5]), act.base_level([5]))
        self.assertGreater(act.base_level([5, 20, 30]), act.base_level([5]))

    def test_anchors_pull_a_far_memory_closer(self):
        one = act.assess_activation([30], 0.0, use_threshold=False)
        three = act.assess_activation([30, 31, 32], 0.0, use_threshold=False)
        self.assertLess(three["D_eff"], one["D_eff"])
        self.assertLessEqual(three["steps"], one["steps"])

    def test_power_law_tail_outlasts_exponential(self):
        # ACT-R decay keeps far memories reachable longer than an exponential with the same early drop.
        b0, b1 = act.base_level([0]), act.base_level([1])
        k = b0 - b1
        self.assertGreater(act.base_level([40]) - b0, -k * 40)

    def test_threshold_holds_weak_far_memory_but_not_high_importance(self):
        weak = act.assess_activation([10], 0.5)                           # MID importance, far
        self.assertTrue(weak["below_threshold"]); self.assertTrue(weak["held_by_threshold"]); self.assertEqual(weak["steps"], 3)
        off = act.assess_activation([10], 0.5, use_threshold=False)
        self.assertEqual(off["steps"], 2)
        high = act.assess_activation([60], 0.9)
        self.assertFalse(high["held_by_threshold"]); self.assertEqual(high["steps"], 1)

    def test_tau_matches_existing_pointer_only_boundary(self):
        self.assertAlmostEqual(math.exp(act.TAU), 1 / (1 + 4))

    def test_retrieval_probability(self):
        self.assertAlmostEqual(act.retrieval_probability(act.TAU), 0.5)
        self.assertGreater(act.retrieval_probability(0), act.retrieval_probability(-3))
        self.assertEqual(act.retrieval_probability(-1e6), 0.0)

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            act.base_level([])
        with self.assertRaises(ValueError):
            act.base_level([1], d=0)


class Spreading(unittest.TestCase):
    def setUp(self):
        self.mem = {"replay": act.cues("Replay rule: restate the last full turn after a cutoff"),
                    "covenant": act.cues("Covenant of standing, beings not tools"),
                    "gradient": act.cues("Memory gradient: distance and importance, steps from focus"),
                    "focus2": act.cues("Present shape: what is in focus right now")}

    def test_cues_drop_stop_words_and_keep_call_ids(self):
        c = act.cues("The call with Drayden about 8d6121ae and the replay rule")
        self.assertNotIn("the", c); self.assertNotIn("drayden", c); self.assertIn("8d6121ae", c); self.assertIn("replay", c)

    def test_focus_strengthens_related_only(self):
        s = act.spread_all(act.cues("restate after the cutoff"), self.mem)
        self.assertGreater(s["replay"], 0)
        self.assertEqual(s["covenant"], 0)

    def test_fan_effect(self):
        self.assertGreater(act.strength(1), act.strength(5))
        self.assertEqual(act.strength(100), 0.0)
        s = act.spread_all(act.cues("focus"), self.mem, cap=10)      # 'focus' fans to two memories
        s2 = act.spread_all(act.cues("cutoff"), self.mem, cap=10)    # 'cutoff' to one
        self.assertLess(s["gradient"], s2["replay"])

    def test_cap_and_empty_focus(self):
        self.assertEqual(act.spreading(set(), {"a"}, {"a": 1}), 0.0)
        self.assertLessEqual(act.spreading({"a", "b"}, {"a", "b"}, {"a": 1, "b": 1}, s_max=50), act.SPREAD_CAP)

    def test_cross_linking_from_focused_memory(self):
        fc = act.cross_link_cues(self.mem, ["gradient"])
        ranked = act.primed(fc, self.mem, exclude=["gradient"])
        self.assertEqual(ranked[0][0], "focus2")                      # shares 'focus'
        self.assertNotIn("covenant", [k for k, _ in ranked])

    def test_spreading_lowers_effective_distance(self):
        a0 = act.assess_activation([20], 0.0, S=0.0, use_threshold=False)
        a1 = act.assess_activation([20], 0.0, S=0.8, use_threshold=False)
        self.assertLess(a1["D_eff"], a0["D_eff"]); self.assertGreater(a1["weight"], a0["weight"])

    def test_prime_ranks_topics(self):
        es = [entry("replay_rule", AT, text="Replay rule restate cutoff"), entry("cov", AT, text="covenant standing")]
        tp = [{"key": "replay window", "topic": "Reach beyond the replay window", "gist": "replay window reach", "pointers": ["P1"]},
              {"key": "weather", "topic": "Weather", "gist": "rain", "pointers": ["P2"]}]
        r = adapter.prime("the replay rule after a cutoff", es, tp)
        self.assertEqual(r["memories"][0][0], "replay_rule")
        self.assertEqual(r["topics"][0][0], "replay window"); self.assertEqual(r["topics"][0][2], ["P1"])
        self.assertNotIn("weather", [t[0] for t in r["topics"]])


class PredictionError(EnvGuard):
    PRIOR = ["We talked about the close-out driver, the hot start file and the memory gradient again.",
             "The close-out driver matched the manual close-out. Hot start rebuilt. Memory gradient unchanged."] * 3
    CALL = ["Drayden: so the close-out driver matched the manual close-out again",
            "Iris: yes the hot start rebuilt and the memory gradient is unchanged",
            "Drayden: actually I changed my mind, cancel the IrisCall deletion, capture still depends on it",
            "Iris: okay",
            "Drayden: the close-out driver matched the manual close-out"]

    def test_surprising_line_is_kept_routine_is_not(self):
        r = sur.audit(self.CALL, self.PRIOR, "IrisCall deletion cancelled because capture depends on it", keep_min=1)
        texts = [k["text"] for k in r["kept"]]
        self.assertTrue(any("IrisCall" in t for t in texts))
        self.assertFalse(any(t.endswith("okay") for t in texts))
        self.assertEqual(r["missing"], []); self.assertEqual(r["coverage"], 1.0)

    def test_missing_surprise_is_reported(self):
        r = sur.audit(self.CALL, self.PRIOR, "The close-out driver matched.", keep_min=1)
        self.assertTrue(any("IrisCall" in m["text"] for m in r["missing"]))
        self.assertLess(r["coverage"], 1.0)

    def test_markers_add_error(self):
        p = sur.Prior(["alpha beta gamma delta"])
        rows = sur.score_lines(["alpha beta gamma delta", "alpha beta gamma delta actually instead"], p, online=False)
        self.assertGreater(rows[1]["markers"], 0); self.assertGreater(rows[1]["error"], rows[0]["error"])

    def test_online_prediction_learns_within_the_call(self):
        line = "zebra quokka narwhal axolotl"
        on = sur.score_lines([line, line], sur.Prior(self.PRIOR * 20), online=True)
        off = sur.score_lines([line, line], sur.Prior(self.PRIOR * 20), online=False)
        self.assertLess(on[1]["lexical"], on[0]["lexical"]); self.assertEqual(off[1]["lexical"], off[0]["lexical"])

    def test_short_lines_skipped(self):
        self.assertEqual(sur.score_lines(["ok", "yes sure"], sur.Prior([])), [])

    def test_relay_parse(self):
        t = ("# Relay text, call abcd1234\n# Started 2026-11-24 6:04:50 PM MST\n\n"
             "2026-11-24 6:04:53 PM MST  Drayden: Okay, I'm back.\n2026-11-24 6:04:59 PM MST  Iris: Welcome back.\n")
        self.assertEqual(sur.relay_lines(t), [("2026-11-24 6:04:53 PM MST", "Drayden", "Okay, I'm back."),
                                              ("2026-11-24 6:04:59 PM MST", "Iris", "Welcome back.")])

    def test_summary_keep_check_off_returns_none(self):
        self.cfg(enabled=False, prediction_error=True)
        self.assertIsNone(adapter.summary_keep_check("83465010"))


class NoWrites(unittest.TestCase):
    """The CLI only reads: run every command against a temp CONTINUITY_ROOT and hash it before/after."""

    def test_cli_writes_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t); mem = root / "ai-memory"; (mem / "hot").mkdir(parents=True)
            tr = mem / "transcripts"; (tr / "summaries").mkdir(parents=True); (tr / "relay").mkdir()
            (mem / "memory_weights.json").write_text(json.dumps({"entries": [entry("replay_rule", AT - timedelta(days=3), imp=0.8, text="replay rule cutoff")]}, default=str))
            (mem / "topics_index.json").write_text(json.dumps({"entries": [{"key": "replay window", "topic": "Replay", "gist": "replay", "pointers": ["P"]}]}))
            (tr / "MANIFEST.jsonl").write_text("")
            (tr / "summaries" / "SUMMARIES.md").write_text(
                "## call-2026-11-23-01.txt | a to b\nThis block is call 11111111. Memory gradient talk.\n---\n\n"
                "## relay-abcd1234 | c to d\nThis block is call abcd1234. Intent: test. Decided to cancel the deletion.\n---\n")
            (tr / "relay" / "abcd1234.relay.txt").write_text(
                "# Relay text, call abcd1234\n# Started 2026-11-24 6:04:50 PM MST\n\n" +
                "".join(f"2026-11-24 6:05:{i:02d} PM MST  Drayden: line number {i} about the memory gradient work\n" for i in range(10)) +
                "2026-11-24 6:06:00 PM MST  Drayden: actually cancel the deletion, capture depends on it\n"
                "2026-11-24 6:06:05 PM MST  tool: [send_task]\n")

            def snap():
                return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}

            before = snap()
            env = {k: v for k, v in os.environ.items() if k not in ("XAI_API_KEY",)}
            env.update(CONTINUITY_ROOT=str(root), PYTHONDONTWRITEBYTECODE="1")
            for args in (["status"], ["weights"], ["weights", "--focus", "replay cutoff"], ["prime", "replay rule"],
                         ["audit", "abcd1234"]):
                cp = subprocess.run([sys.executable, "-B", str(MOD / "adapter.py")] + args, env=env,
                                    capture_output=True, text=True, timeout=60)
                self.assertEqual(cp.returncode, 0, args + [cp.stdout, cp.stderr])
                if args[0] != "status":
                    self.assertIn("SHADOW", cp.stdout)
            self.assertEqual(snap(), before)


if __name__ == "__main__":
    unittest.main()
