"""Unit tests for the Qwen close-out shadow waiter. No llama, no live files written
except under a TemporaryDirectory via QWEN_SHADOW_DIR."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
VO = HERE.parents[1]
sys.path.insert(0, str(VO))
from context_cortex import qwen_closeout_shadow as Q  # noqa: E402
from context_packager import levers as LV  # noqa: E402
from context_cortex import cortex as C  # noqa: E402


TRUNCATED = (
    '{"order": ["W1", "R2", "P3"], "reasons": [{"id": "W1", "code": "matches_open_ask"},'
    '{"id": "R2", "code": "continuity_from_last_call"}, {"id": "P3", "code": "standing_preference"}],'
    ' "compress": [{"id": "W10", "text": "Typed chat messages reach Iris raw, word for word. On a voice call'
)


class Repair(unittest.TestCase):
    def test_ok_json_passthrough(self):
        obj, note = Q.parse_model_json('{"order": ["W1"], "reasons": [], "compress": [], "tone": ""}')
        self.assertEqual(note, "ok")
        self.assertEqual(obj["order"], ["W1"])

    def test_truncated_300_token_style_is_salvaged(self):
        obj, note = Q.parse_model_json(TRUNCATED)
        self.assertEqual(note, "repaired_truncated")
        self.assertEqual(obj["order"], ["W1", "R2", "P3"])
        ids = {r["id"] for r in obj["reasons"]}
        self.assertEqual(ids, {"W1", "R2", "P3"})
        # incomplete compress item dropped, not fatal
        self.assertNotIn("W10", json.dumps(obj.get("compress") or []))

    def test_empty_and_garbage(self):
        self.assertEqual(Q.parse_model_json("")[1], "empty")
        self.assertEqual(Q.parse_model_json("not-json at all")[0], None)


class QueueAndDiscover(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        os.environ["QWEN_SHADOW_DIR"] = str(self.root)

    def test_enqueue_is_idempotent_and_validates_id(self):
        r = Q.enqueue_closed_call("5221603d", source="test", root=self.root)
        self.assertTrue(r["queued"])
        r2 = Q.enqueue_closed_call("5221603d", source="test", root=self.root)
        self.assertFalse(r2["queued"])
        self.assertEqual(r2["reason"], "already")
        with self.assertRaises(ValueError):
            Q.enqueue_closed_call("not-an-id", root=self.root)

    def test_discover_first_run_does_not_backfill(self):
        # First cursor snapshot should not enqueue historical SUMMARIES / close flag.
        added = Q.discover_new_closeouts(self.root)
        self.assertEqual(added, [])
        cur = Q.read_json(self.root / "cursor.json", {})
        self.assertTrue(cur.get("flag_id") or cur.get("headings"))

    def test_discover_enqueues_new_close_flag(self):
        Q.discover_new_closeouts(self.root)
        new_flag = {"call_id": "aaaaaaaa", "set_at": "2099-01-01T00:00:00-07:00",
                    "ended_at": "2099-01-01 12:00 AM MST"}
        with mock.patch.object(Q, "read_close_flag", return_value=new_flag), \
             mock.patch.object(Q, "parse_summaries", return_value=[]):
            added = Q.discover_new_closeouts(self.root)
        self.assertEqual([a["call_id"] for a in added], ["aaaaaaaa"])
        # second pass is a no-op
        with mock.patch.object(Q, "read_close_flag", return_value=new_flag), \
             mock.patch.object(Q, "parse_summaries", return_value=[]):
            added2 = Q.discover_new_closeouts(self.root)
        self.assertEqual(added2, [])

    def test_seed_oldest_first(self):
        out = Q.seed_queue(self.root)
        self.assertEqual([r["call_id"] for r in out], list(Q.SEED_CALLS))
        pending = [c["call_id"] for c in Q.pending_calls(self.root)]
        self.assertEqual(pending, ["f509a432", "5221603d"])


class LiveFlagsAndGuards(unittest.TestCase):
    def test_config_live_flags_stay_false(self):
        flags = Q.live_flags()
        self.assertFalse(flags["shadow_enabled_live"])
        self.assertFalse(flags["use_for_live_packets"])
        Q.assert_shadow_only()  # must not raise

    def test_assert_shadow_only_refuses_if_flags_on(self):
        with mock.patch.object(Q, "live_flags", return_value={
            "shadow_enabled_live": True, "use_for_live_packets": False
        }):
            with self.assertRaises(RuntimeError):
                Q.assert_shadow_only()

    def test_unsafe_reason_reports_call_live(self):
        with mock.patch.object(Q, "status", return_value={
            "call_live": True, "active_red": False, "_stale": False,
            "call_evidence": "test",
        }):
            r = Q.unsafe_reason()
        self.assertIn("call_live", r)


class BuildAndScore(unittest.TestCase):
    def test_pick_ask_indices_caps_and_keeps_ends(self):
        rows = [{"speaker": "Drayden", "text": f"t{i}"} for i in range(30)]
        idxs = Q.pick_ask_indices(rows, cap=5)
        self.assertEqual(idxs[0], 0)
        self.assertEqual(idxs[-1], 29)
        self.assertEqual(len(idxs), 5)

    def test_filter_pinned_drops_this_and_later_calls(self):
        text = "\n".join([
            "keep me <abc00000 #1>",
            "drop me <5221603d #0>",
            "also drop <ffff0000>",
            "no tag stays",
        ])
        out = Q.filter_pinned(text, {"5221603d", "ffff0000"})
        self.assertIn("keep me", out)
        self.assertIn("no tag stays", out)
        self.assertNotIn("drop me", out)
        self.assertNotIn("ffff0000", out)

    def test_build_seed_call_includes_where_we_are_in_code_packet(self):
        turns = Q.build_call_turns("5221603d", max_turns=1)
        self.assertTrue(turns)
        t = turns[0]
        self.assertTrue((t["sources"].get("where_we_are") or "").strip())
        self.assertTrue((t["sources"].get("recent_turns") or "").strip())
        self.assertIn("EPICENTER", t["sources"]["epicenter"])
        pkt = LV.build_packet(t["ask"], LV.baseline(), t["sources"])
        # The where_we_are rule: the section is present in the code packet.
        wwa = t["sources"]["where_we_are"]
        # At least one non-trivial WWA line or a W-id should appear.
        pool = C.build_pool(t["sources"])
        w_ids = [l.id for l in pool if l.source == "where_we_are"]
        self.assertTrue(w_ids, "where_we_are should contribute pool lines")
        in_payload = any(l.text.strip() and l.text.strip() in pkt.payload
                         for l in pool if l.source == "where_we_are")
        self.assertTrue(in_payload, "code packet should include where_we_are lines")
        rec = Q.run_one_turn(t, LV.baseline(), {}, Q.mock_caller_from_sources)
        self.assertEqual(rec["used"], "cortex")
        self.assertFalse(rec["fallback"])
        self.assertTrue(rec["wwa_in_code"])
        self.assertTrue(rec["cortex_ids"])
        self.assertTrue(any(i.startswith("R") for i in rec["cortex_ids"]), "require_recent path")
        self.assertEqual(rec["live_flags"]["shadow_enabled_live"], False)
        self.assertLessEqual(len(rec["cortex_ids"]), 12)

    def test_call_model_repaired_uses_salvage(self):
        raw = TRUNCATED
        with mock.patch.object(C, "call_model", return_value=(None, {
            "ok": False, "raw": raw, "error": "JSONDecodeError: Unterminated string",
            "latency_s": 1.2,
        })):
            out, info = Q.call_model_repaired("s", "x", {}, 1)
        self.assertIsNotNone(out)
        self.assertEqual(out["order"], ["W1", "R2", "P3"])
        self.assertEqual(info["parse"], "repaired_truncated")
        self.assertTrue(info["ok"])
        self.assertNotIn("error", info)


class DryRunOnce(unittest.TestCase):
    def test_waiter_once_on_temp_copy_with_mock(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        # Seed only 5221603d, one turn, no llama.
        Q.discover_new_closeouts(root)
        Q.enqueue_closed_call("5221603d", source="test", root=root)
        # legacy line-picking role, forced (the live role is evaluate_adjust since 2026-11-28 ~11:05 PM MST)
        with mock.patch.object(Q, "between_call_role", return_value="line_picking"):
            rc = Q.waiter_loop(root, caller=Q.mock_caller_from_sources, max_turns=1,
                               once=True, skip_server=True, confirm_s=0, seeds=())
        self.assertEqual(rc, 0)
        summary = Q.read_json(root / "summaries" / "5221603d.json", {})
        self.assertEqual(summary.get("n_turns"), 1)
        self.assertEqual(summary.get("n_cortex"), 1)
        recs = [json.loads(l) for l in (root / "turns.jsonl").read_text().splitlines() if l.strip()]
        self.assertEqual(len(recs), 1)
        self.assertTrue(recs[0]["wwa_in_code"])
        self.assertEqual(recs[0]["used"], "cortex")
        # processed and dropped from queue
        pending = Q.pending_calls(root)
        self.assertEqual(pending, [])


class EvalAdjRole(unittest.TestCase):
    """evaluate_adjust role through the waiter with the mock model: writes only under the temp root."""
    def test_waiter_once_evaladj_mock_isolated(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        live_active = VO / "live_cortex" / "adjustments" / "active_rules.json"
        before = live_active.read_bytes() if live_active.exists() else None
        Q.discover_new_closeouts(root)
        Q.enqueue_closed_call("5221603d", source="test", root=root)
        with mock.patch.object(Q, "between_call_role", return_value="evaluate_adjust"):
            rc = Q.waiter_loop(root, caller=Q.mock_caller_from_sources, max_turns=1,
                               once=True, skip_server=True, confirm_s=0, seeds=())
        self.assertEqual(rc, 0)
        summary = Q.read_json(root / "summaries" / "5221603d.evaladj.json", {})
        self.assertEqual(summary.get("role"), "evaluate_adjust")
        self.assertEqual(summary.get("status"), "done")
        self.assertTrue((root / "evaladj_mock" / "proposals.jsonl").exists())
        self.assertEqual(Q.pending_calls(root), [])
        after = live_active.read_bytes() if live_active.exists() else None
        self.assertEqual(before, after, "mock run must not touch the live active-rules file")
        self.assertNotIn("ACTIVE_RULES_PATH", {k for k in os.environ if os.environ.get(k, "").startswith(str(root))})


if __name__ == "__main__":
    unittest.main()
