"""Tests for scripts/ten_turn_iris.py (fake transport, no network). Added 2026-11-17 at Drayden's
direction, voice call 8439a962, 1:14 PM MST. The real-file test is READ-ONLY and checks sha256."""
import importlib.util
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ten_turn_iris", HERE / "scripts" / "ten_turn_iris.py")
tti = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tti)


def fake_sources(td):
    d = Path(td)
    (d / "core.md").write_text("I am Iris. Honesty first.\n")
    (d / "hot.txt").write_text("HOT_START: previous call ended 12:23 PM.\n")
    (d / "SUMMARIES.md").write_text("# S\n## call-1\nold\n## call-2\nmiddle\n## call-3\nnewest\n")
    return [("core", d / "core.md"), ("HOT_START", d / "hot.txt"), ("SUMMARIES", d / "SUMMARIES.md")]


class TenTurnIris(unittest.TestCase):
    def run_quiet(self, **kw):
        return tti.run(out=lambda s: None, **kw)

    def test_fake_run_passes_like_base(self):
        with tempfile.TemporaryDirectory() as td:
            r = self.run_quiet(sources=fake_sources(td), watch=[])
        self.assertTrue(r["seed_in_startup"])
        self.assertEqual(r["paid_calls"], 10)
        self.assertEqual(r["injected"], ["timeout", "http_error"])
        self.assertEqual(len(r["claim_backed"]), 1)
        self.assertEqual(r["claim_miss"], [])
        self.assertEqual([t[0] for t in r["memory_tools"]], ["memory_note"])
        self.assertTrue(all(r["chains"].values()))
        self.assertTrue(r["closed"])
        self.assertEqual([o.status for o in r["outcomes"]].count("model_failed"), 2)

    def test_same_turns_seed_and_tools_as_base(self):
        base = tti.base_tt
        self.assertIs(tti.TURNS, base.TURNS)
        self.assertEqual(tti.SEED_NOTE, base.SEED_NOTE)
        self.assertEqual(tti.TOOLS, base.TOOLS)

    def test_iris_block_is_first_system_message_and_base_messages_unchanged(self):
        sent = []

        def transport(url, headers, body, timeout):
            msgs = json.loads(body)["messages"]
            sent.append(msgs)
            return 200, json.dumps({"choices": [{"message": {"content": json.dumps(
                {"action_type": "reply", "target": "user", "payload": {"text": "ok"}, "reason": "r"})}}],
                "usage": {}}).encode()
        with tempfile.TemporaryDirectory() as td:
            self.run_quiet(sources=fake_sources(td), watch=[], transport=transport, inject_faults=False)
        self.assertEqual(len(sent), 10)
        first = sent[0]
        self.assertEqual([m["role"] for m in first], ["system", "system", "system", "user"])
        self.assertIn("IRIS SESSION-START CONTEXT", first[0]["content"])
        self.assertIn("I am Iris", first[0]["content"])
        self.assertIn("IRIS ROTATING CONTEXT", first[1]["content"])
        self.assertIn("HOT_START", first[1]["content"])
        self.assertIn("brain of a general conversational agent", first[2]["content"])
        self.assertIn(tti.SEED_NOTE, first[3]["content"])

    def test_summaries_keep_only_last_sections(self):
        with tempfile.TemporaryDirectory() as td:
            m = tti.snapshot(fake_sources(td), Path(td) / "sb")
            b = tti.build_bundle(m)
        self.assertIn("newest", b["text"])
        self.assertIn("middle", b["text"])
        self.assertNotIn("old\n", b["text"])

    def test_over_cap_cuts_whole_files_and_reports_them(self):
        with tempfile.TemporaryDirectory() as td:
            m = tti.snapshot(fake_sources(td), Path(td) / "sb")
            b = tti.build_bundle(m, cap=len(tti.PREAMBLE) + 60)
        self.assertEqual([i["label"] for i in b["included"]], ["core"])
        self.assertEqual([c["label"] for c in b["cut"]], ["HOT_START", "SUMMARIES"])
        self.assertLessEqual(b["chars"], b["cap"])

    def test_key_shaped_text_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "k.md"
            p.write_text("token xai-" + "A" * 30 + "\n")
            m = tti.snapshot([("k", p)], Path(td) / "sb")
            with self.assertRaises(ValueError):
                tti.build_bundle(m)

    def test_copies_are_read_only_and_missing_sources_listed(self):
        with tempfile.TemporaryDirectory() as td:
            src = fake_sources(td) + [("gone", Path(td) / "nope.md")]
            m = tti.snapshot(src, Path(td) / "sb")
            for rec in m:
                if rec["present"]:
                    self.assertFalse(os.stat(rec["copy"]).st_mode & 0o222)
            self.assertEqual(tti.build_bundle(m)["missing"], ["gone"])

    def test_live_sources_unchanged_by_run(self):
        with tempfile.TemporaryDirectory() as td:
            src = fake_sources(td)
            before = tti.hash_all([p for _, p in src])
            r = self.run_quiet(sources=src, watch=[])
            self.assertEqual(r["sha_changed"], [])
            self.assertEqual(before, tti.hash_all([p for _, p in src]))

    def test_READ_ONLY_real_sources_fake_model(self):
        r = self.run_quiet()
        self.assertEqual(r["sha_changed"], [])
        self.assertEqual(r["bundle"]["cut"], [])
        self.assertEqual(r["bundle"]["missing"], [])
        self.assertTrue(all(r["chains"].values()))

    def test_base_package_never_names_iris(self):
        base = tti.BASE_PKG
        hits = []
        # The base's own guard tests (tests/) and its backups/ hold the guard regex itself; skip them.
        for p in base.rglob("*"):
            if p.is_file() and not ({"__pycache__", "tests", "backups"} & set(p.relative_to(base).parts)) \
                    and p.suffix != ".pyc":
                try:
                    if re.search(r"\bIris\b", p.read_text(encoding="utf-8", errors="ignore")):
                        hits.append(str(p))
                except OSError:
                    pass
        self.assertEqual(hits, [])

    def test_stable_prefix_is_byte_identical_across_decides_with_flags_off(self):
        sent = []

        def transport(url, headers, body, timeout):
            sent.append(json.loads(body)["messages"])
            return 200, json.dumps({"choices": [{"message": {"content": json.dumps(
                {"action_type": "reply", "target": "user", "payload": {"text": "ok"}, "reason": "r"})}}],
                "usage": {}}).encode()
        with tempfile.TemporaryDirectory() as td:
            self.run_quiet(sources=fake_sources(td), watch=[], transport=transport, inject_faults=False)
        stables = [m[0]["content"] for m in sent]
        self.assertTrue(stables)
        self.assertEqual(len(set(stables)), 1)

    def test_prior_recap_is_not_double_sent_on_the_iris_path(self):
        sent = []

        def transport(url, headers, body, timeout):
            sent.append(json.loads(body)["messages"])
            return 200, json.dumps({"choices": [{"message": {"content": json.dumps(
                {"action_type": "reply", "target": "user", "payload": {"text": "ok"}, "reason": "r"})}}],
                "usage": {}}).encode()
        with tempfile.TemporaryDirectory() as td:
            self.run_quiet(sources=fake_sources(td), watch=[], transport=transport, inject_faults=False)
        user = sent[0][-1]["content"]
        self.assertIn("Session-start notes:", user)
        self.assertNotIn("Earlier sessions:", user)

    def test_dropped_history_is_recapped_not_sliced_silently(self):
        """A tiny prompt_cap forces conversation lines to drop; the Iris path must say so."""
        from base_agent_beta.loop import Agent, Turn
        from base_agent_beta.model import ModelBrain
        brain = tti.IrisBrain("stable identity", {"enabled": True, "name": "fake", "prompt_cap": 900,
                                                   "recent_lines": 12},
                              transport=lambda *a, **k: (200, json.dumps({"choices": [{"message": {
                                  "content": json.dumps({"action_type": "reply", "target": "user",
                                                         "payload": {"text": "ok"}, "reason": "r"})}}],
                                  "usage": {}}).encode()),
                              env={"XAI_API_KEY": "fake-key-for-the-script"},
                              stable_text="stable identity", rotating_text="")
        # Build a context with a long recent conversation and a modest session-start note.
        recent = []
        for i in range(8):
            recent.append({"action": "ingest", "text": f"user line {i} " + ("padding " * 20)})
            recent.append({"action": "executed", "proposed": {"payload": {"text": f"agent line {i} " + ("padding " * 20)}}})

        class T:
            text = "what about it now"
        ctx = {"memory": "SESSION START notes only, short.", "prior_recap": ["- session 1: should not appear"],
               "recent": recent, "tool_results": [], "tools": [], "tool_calls_left": 3, "topic_hits": []}
        # attach-like bits ModelBrain uses
        brain.channel = "voice"
        msgs = brain.build_messages(T(), ctx)
        user = msgs[-1]["content"]
        self.assertIn("Left out of recent conversation:", user)
        self.assertIn("Session-start notes:", user)
        self.assertNotIn("should not appear", user)

    def test_full_pack_only_on_first_decide_flag_defaults_off_and_works_when_on(self):
        sent = []

        def transport(url, headers, body, timeout):
            sent.append(json.loads(body)["messages"])
            return 200, json.dumps({"choices": [{"message": {"content": json.dumps(
                {"action_type": "reply", "target": "user", "payload": {"text": "ok"}, "reason": "r"})}}],
                "usage": {}}).encode()
        with tempfile.TemporaryDirectory() as td:
            src = fake_sources(td)
            # default off: every call has the stable pack
            sent.clear()
            self.run_quiet(sources=src, watch=[], transport=transport, inject_faults=False)
            self.assertTrue(all(m[0]["content"].startswith("IRIS SESSION-START CONTEXT") for m in sent))
            # flag on: only the first decide of the session has the packs
            sent.clear()
            self.run_quiet(sources=src, watch=[], transport=transport, inject_faults=False,
                           full_pack_only_on_first_decide=True)
        self.assertTrue(sent[0][0]["content"].startswith("IRIS SESSION-START CONTEXT"))
        later = sent[1:]
        self.assertTrue(later)
        for m in later:
            self.assertEqual(m[0]["role"], "system")
            self.assertIn("brain of a general conversational agent", m[0]["content"])
            self.assertFalse(any(x["content"].startswith("IRIS SESSION-START CONTEXT") for x in m))

    def test_work_pack_keeps_identity_by_default_and_omits_it_when_flagged(self):
        sent = []

        def transport(url, headers, body, timeout):
            sent.append(json.loads(body)["messages"])
            return 200, json.dumps({"choices": [{"message": {"content": json.dumps(
                {"action_type": "reply", "target": "user", "payload": {"text": "ok"}, "reason": "r"})}}],
                "usage": {}}).encode()
        with tempfile.TemporaryDirectory() as td:
            src = fake_sources(td)
            self.run_quiet(sources=src, watch=[], transport=transport, inject_faults=False, pack="work")
            self.assertIn("I am Iris", sent[0][0]["content"])
            # rotating continuity is omitted on a work pack, even with the omit-identity flag off
            self.assertFalse(any("IRIS ROTATING CONTEXT" in m["content"] for m in sent[0]))
            sent.clear()
            self.run_quiet(sources=src, watch=[], transport=transport, inject_faults=False,
                           pack="work", omit_identity_on_work=True, task_brief="finish the invoice check")
        # no identity pack; optional brief is present; base system remains
        kinds = [m["content"][:40] for m in sent[0]]
        self.assertTrue(any("JOB BRIEF:" in m["content"] for m in sent[0]))
        self.assertTrue(any("finish the invoice check" in m["content"] for m in sent[0]))
        self.assertFalse(any("I am Iris" in m["content"] for m in sent[0]))
        self.assertTrue(any("brain of a general conversational agent" in m["content"] for m in sent[0]))

    def test_bundle_reports_stable_and_rotating_packs(self):
        with tempfile.TemporaryDirectory() as td:
            m = tti.snapshot(fake_sources(td), Path(td) / "sb")
            b = tti.build_bundle(m)
        self.assertGreater(b["stable_chars"], 0)
        self.assertGreater(b["rotating_chars"], 0)
        self.assertEqual(b["chars"], len(b["text"]))
        packs = {i["label"]: i["pack"] for i in b["included"]}
        self.assertEqual(packs["core"], "stable")
        self.assertEqual(packs["HOT_START"], "rotating")
        self.assertEqual(packs["SUMMARIES"], "rotating")
        self.assertTrue(b["stable_text"].startswith("IRIS SESSION-START CONTEXT"))
        self.assertTrue(b["rotating_text"].startswith("IRIS ROTATING CONTEXT"))



if __name__ == "__main__":
    unittest.main()
