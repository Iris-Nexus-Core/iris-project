"""Mechanical tests for the evaluate-and-adjust loop (no model, no network, temp dirs only)."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LC = Path(__file__).resolve().parents[1]
VO = LC.parent
IRIS = Path("/workspace/iris")
sys.path.insert(0, str(VO))
sys.path.insert(0, str(LC))
import active_rules as AR  # noqa: E402
import evaladj as EA  # noqa: E402


def fresh(name, path):
    sp = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(sp)
    sys.modules[name] = m
    sp.loader.exec_module(m)
    return m


class TempRules(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.dir = Path(self.td.name)
        self.active = self.dir / "active_rules.json"
        self.env = mock.patch.dict(os.environ, {"EVALADJ_DIR": str(self.dir), "ACTIVE_RULES_PATH": str(self.active)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def write(self, rules):
        self.active.write_text(json.dumps({"v": 1, "version": 0, "rules": rules}))


class Reader(TempRules):
    def test_missing_file_defaults(self):
        self.assertEqual(AR.get("fast_lane.MAX_HITS", 5), 5)

    def test_in_bounds_read(self):
        self.write({"fast_lane.MAX_HITS": 6})
        self.assertEqual(AR.get("fast_lane.MAX_HITS", 5), 6)

    def test_out_of_bounds_and_review_ignored(self):
        self.write({"fast_lane.MAX_HITS": 99, "levers_v2.total_cap_tokens": 9000, "not.a.key": 1})
        self.assertEqual(AR.get("fast_lane.MAX_HITS", 5), 5)
        self.assertEqual(AR.get("levers_v2.total_cap_tokens", 8000), 8000)
        self.assertEqual(AR.overrides("levers_v2."), {})

    def test_corrupt_file_defaults(self):
        self.active.write_text("{not json")
        self.assertEqual(AR.get("fast_lane.MAX_HITS", 5), 5)

    def test_locked_phrase_rejected(self):
        self.assertFalse(AR.phrase_ok("tell guest now"))
        self.assertFalse(AR.phrase_ok("identity file"))
        self.assertFalse(AR.phrase_ok("x(.*)"))
        self.assertTrue(AR.phrase_ok("walk me through"))

    def test_no_identity_or_guardrail_keys(self):
        for k, spec in AR.ALLOWLIST.items():
            low = (k + spec["file"] + spec["location"]).lower()
            for w in ("identity", "guardrail", "consent", "guest", "holism", "pinned.md"):
                self.assertNotIn(w, low, k)


class Readers(TempRules):
    def test_levers_overlay(self):
        self.write({"levers_v2.pinned_notes.cap_tokens": 900})
        from context_packager import levers as LV
        self.assertEqual(LV.active_levers()["pinned_notes"]["cap_tokens"], 900)
        self.write({})
        self.assertEqual(LV.active_levers()["pinned_notes"]["cap_tokens"], 700)

    def test_fast_lane_knobs(self):
        self.write({"fast_lane.MAX_KEYWORDS": 3, "fast_lane.HIT_CHARS": 160})
        fl = fresh("t_fl", VO / "shadow_pipeline" / "fast_lane.py")
        self.assertEqual(len(fl.keywords("alpha bravo charlie delta echoes foxtrot")), 3)
        r = fl.FastLaneResult(keywords=["alpha"])
        r.hits = [{"call": "c", "kind": "relay", "time_mst": "t", "text": "a" * 900}]
        self.assertIn("a" * 160 + " [...]", fl.render(r))

    def test_importance_overlay(self):
        imp = fresh("t_imp", IRIS / "core" / "importance.py")
        self.assertNotIn("open_ask", imp.score("ok walk me through the thing")["kinds"])
        self.write({"importance.extra_phrases.open_ask": ["walk me through"], "importance.WEIGHT.open_ask": 3})
        imp = fresh("t_imp2", IRIS / "core" / "importance.py")
        s = imp.score("ok walk me through the thing")
        self.assertIn("open_ask", s["kinds"])
        self.assertEqual(s["level"], "high")

    def test_hot_cache_budget(self):
        self.write({"hot_cache.RETURN_BUDGET_BYTES": 2400})
        hc = fresh("t_hc", IRIS / "hot_cache" / "hot_cache.py")
        self.assertEqual(hc.RETURN_BUDGET_BYTES, 2400)


class Gate(TempRules):
    CUR = {"fast_lane.MAX_HITS": 5, "levers_v2.pinned_notes.cap_tokens": 700,
           "importance.extra_phrases.open_ask": [], "levers_v2.total_cap_tokens": 8000}
    EV = {"T1"}

    def p(self, key, val, conf=0.8, ev=("T1",)):
        return {"rule_key": key, "proposed_value": val, "confidence": conf, "evidence": list(ev)}

    def test_routes(self):
        sc = EA.static_check
        self.assertEqual(sc(self.p("fast_lane.MAX_HITS", "6"), self.CUR, self.EV)[0], "apply")
        self.assertEqual(sc(self.p("fast_lane.MAX_HITS", "9"), self.CUR, self.EV)[0], "review")       # bounds
        self.assertEqual(sc(self.p("levers_v2.pinned_notes.cap_tokens", "1200"), self.CUR, self.EV)[0], "review")  # step
        self.assertEqual(sc(self.p("levers_v2.pinned_notes.cap_tokens", "1000"), self.CUR, self.EV)[0], "apply")
        self.assertEqual(sc(self.p("levers_v2.total_cap_tokens", "7000"), self.CUR, self.EV)[0], "review")  # review-only
        self.assertEqual(sc(self.p("bogus", "1"), self.CUR, self.EV)[0], "review")
        self.assertEqual(sc(self.p("fast_lane.MAX_HITS", "6", conf=0.2), self.CUR, self.EV)[0], "review")
        self.assertEqual(sc(self.p("fast_lane.MAX_HITS", "6", ev=("T9",)), self.CUR, self.EV)[0], "review")
        self.assertEqual(sc(self.p("fast_lane.MAX_HITS", "five"), self.CUR, self.EV)[0], "review")
        self.assertEqual(sc(self.p("importance.extra_phrases.open_ask", "walk me through"), self.CUR, self.EV)[0], "apply")
        self.assertEqual(sc(self.p("importance.extra_phrases.open_ask", "ask personb"), self.CUR, self.EV)[0], "review")

    def test_end_to_end_mock_apply_review_rollback(self):
        run = EA.process_call("f509a432", EA.mock_model, run_suites=False, log=lambda m: None)
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["n_applied"], 2)
        self.assertEqual(run["n_review"], 2)
        doc = json.loads(self.active.read_text())
        self.assertEqual(doc["rules"]["fast_lane.MAX_HITS"], 6)
        self.assertEqual(doc["version"], 2)
        baks = list(self.dir.glob("active_rules.json.backup-*-pre-qwen-adj-qa-f509a432-*"))
        self.assertEqual(len(baks), 2)
        props = [json.loads(l) for l in (self.dir / "proposals.jsonl").read_text().splitlines()]
        for k in ("id", "call", "time_mst", "rule_file", "rule_key", "location", "current_value", "proposed_value",
                  "reason", "evidence", "expected_effect", "confidence"):
            self.assertIn(k, props[0])
        ev = props[0]["evidence"][0]
        self.assertTrue({"call", "time_mst", "src", "off", "len"} <= set(ev))
        with open(ev["src"], "rb") as f:
            f.seek(ev["off"])
            self.assertTrue(json.loads(f.read(ev["len"]))["turn_id"])
        with mock.patch.object(EA, "unsafe_reason", return_value=None):
            r = EA.rollback()
        self.assertTrue(r["ok"])
        doc = json.loads(self.active.read_text())
        self.assertNotIn("importance.extra_phrases.open_ask", doc["rules"])
        self.assertEqual(doc["rules"].get("fast_lane.MAX_HITS"), 6)

    def test_rollback_refused_when_live(self):
        with mock.patch.object(EA, "unsafe_reason", return_value="call_live x"):
            self.assertFalse(EA.rollback()["ok"])

    def test_auto_apply_off_sends_all_to_review(self):
        with mock.patch.object(EA, "auto_apply_on", return_value=False):
            run = EA.process_call("f509a432", EA.mock_model, run_suites=False, log=lambda m: None)
        self.assertEqual(run["n_applied"], 0)
        self.assertEqual(run["n_review"], 4)

    def test_mock_refuses_live_dir(self):
        with mock.patch.dict(os.environ, {"EVALADJ_DIR": "", "ACTIVE_RULES_PATH": ""}):
            with self.assertRaises(RuntimeError):
                EA.process_call("f509a432", EA.mock_model, run_suites=False, log=lambda m: None)


class Prompt(unittest.TestCase):
    def test_prompt_is_evaluate_adjust_and_has_no_locked_text(self):
        data = EA.collect("f509a432")
        pr = EA.render_prompt(data)
        self.assertIn("propose adjustments", EA.SYSTEM)
        self.assertIn("You do not pick lines", EA.SYSTEM)
        self.assertIn("fast_lane.MAX_HITS", pr)
        g = (IRIS / "ai-memory" / "GUARDRAILS.md")
        if g.exists():
            for line in g.read_text(encoding="utf-8").splitlines():
                if len(line.strip()) > 40:
                    self.assertNotIn(line.strip(), pr)
        self.assertNotIn("# IDENTITY_CORE", pr)
        sch = EA.schema(data)
        self.assertEqual(sch["properties"]["proposals"]["maxItems"], EA.MAX_PROPOSALS)

    def test_old_selector_prompt_kept(self):
        txt = (VO / "context_cortex" / "cortex.py").read_text()
        self.assertIn("You are Iris's context selector", txt)


if __name__ == "__main__":
    unittest.main()
