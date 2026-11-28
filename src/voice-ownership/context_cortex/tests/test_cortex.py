"""Verifier and locked-slice bypass tests. No model: a fake caller stands in for the server."""
import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from context_cortex import cortex as C
from context_packager import levers as LV

SRC = LV.load_sources()
SRC = dict(SRC)
SRC["epicenter"] = ("E1 Drayden 9:00 PM \"Check the 60 Hz loop and report file names.\"\n"
                    "E2 Iris 9:01 PM spoken reply about thinking_box.py reading beats.json at 60 Hz.\n")
SRC["where_we_are"] = ("### Open threads\n- Voice ownership Phase A built on the box; packager cap 8,000 tokens, not live.\n"
                       "- Guest's speech-layer consent GIVEN, guest_here stays OFF.\n"
                       "- PersonB guard: concepts travel, plumbing stays home.\n"
                       "- Rolling summary layers loaded on this call; mid-call rewrite every ten exchanges was not run because no 8-hex id existed until hang-up, so the layer stayed as built at 8:50 PM.\n")
LEV = LV.baseline()



def pick(ids, compress=None, tone=""):
    """Valid shadow-model output: a reason code for every id, and a recent-turn id when the pool has one."""
    ids = list(ids)
    pool = C.build_pool(SRC)
    rec = [l.id for l in pool if l.source == "recent_turns"]
    max_order = int(C.CFG.get("max_order", 12))
    if rec and not any(i in rec for i in ids):
        ids.append(rec[-1])
    if len(ids) > max_order:
        ids = ids[: max_order - (1 if rec and rec[-1] not in ids[:max_order] else 0)]
        if rec and rec[-1] not in ids:
            ids = ids[: max_order - 1] + [rec[-1]]
    return {"order": ids,
            "reasons": [{"id": i, "code": "matches_open_ask"} for i in ids],
            "compress": compress or [], "tone": tone}


def fake(out):
    def caller(static, suffix, sch, timeout):
        caller.prompt = static + suffix
        caller.schema = sch
        return (out, {"ok": True, "latency_s": 0.01}) if out is not None else (None, {"error": "TimeoutError: t"})
    return caller


class TestCortex(unittest.TestCase):
    def pool(self):
        return C.build_pool(SRC)

    def test_locked_never_in_pool_or_prompt(self):
        pool = self.pool()
        txt = "\n".join(l.text for l in pool)
        self.assertNotIn("Guest", txt)
        self.assertNotIn("PersonB", txt)
        f = fake(pick([]))
        C.shadow_build("ask", SRC, LEV, caller=f)
        self.assertTrue(C.prompt_has_no_locked(f.prompt, SRC))
        for ln in SRC["guardrails"].splitlines():
            if len(ln.strip()) > 40:
                self.assertNotIn(ln.strip(), f.prompt)

    def test_identity_line_copies_excluded(self):
        src = dict(SRC)
        idl = next(l for l in SRC["identity_core"].splitlines() if len(l.strip()) > 60)
        src["where_we_are"] = SRC["where_we_are"] + "\n" + idl + "\n"
        f = fake(pick([]))
        C.shadow_build("ask", src, LEV, caller=f)
        self.assertNotIn(idl.strip(), f.prompt)
        self.assertTrue(C.prompt_has_no_locked(f.prompt, src))

    def test_locked_inserted_and_verified(self):
        pool = self.pool()
        ids = [l.id for l in pool]
        res, det, _ = C.shadow_build("ask", SRC, LEV, caller=fake(pick(ids)))
        self.assertEqual(res.used, "cortex", res.reasons)
        for k in ("identity_sha256_match", "guardrails_sha256_match", "guardrails_bytes_in_packet",
                  "guest_consent_line_verbatim", "drayden_lines_verbatim", "under_cap",
                  "picks_have_reasons", "recent_present_when_available"):
            self.assertTrue(res.checks[k], k)
        self.assertIn(SRC["guardrails"], res.text)

    def test_tampered_guardrails_fall_back(self):
        src = dict(SRC); src["guardrails"] = SRC["guardrails"].replace("Guest", "Gwyn")
        res, _, _ = C.shadow_build("ask", src, LEV, caller=fake({"order": [], "compress": [], "tone": ""}))
        self.assertEqual(res.used, "fallback")
        self.assertFalse(res.checks["guardrails_sha256_match"])

    def test_unknown_id_falls_back(self):
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake({"order": ["W999"], "compress": [], "tone": ""}))
        self.assertEqual(res.used, "fallback")
        self.assertTrue(any("unknown" in r for r in res.reasons))

    def test_timeout_falls_back(self):
        res, det, _ = C.shadow_build("ask", SRC, LEV, caller=fake(None))
        self.assertEqual(res.used, "fallback")
        self.assertTrue(det.payload)   # deterministic packet still built

    def test_drayden_line_never_compressed(self):
        pool = self.pool()
        d = next(l for l in pool if l.drayden)
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(
            pick([d.id], compress=[{"id": d.id, "text": "he wants a thing"}])))
        self.assertNotIn(d.id, res.compressed)
        self.assertTrue(any("Drayden" in f for f in res.flags))
        self.assertIn(d.text, res.text)

    def test_schema_blocks_drayden_compression(self):
        pool = self.pool()
        enum = C.schema(pool)["properties"]["compress"]["items"]["properties"]["id"]["enum"]
        for l in pool:
            if l.drayden:
                self.assertNotIn(l.id, enum)

    def test_schema_12_id_cap_and_required_reasons(self):
        sch = C.schema(self.pool())
        self.assertEqual(sch["properties"]["order"]["maxItems"], 12)
        self.assertIn("reasons", sch["required"])
        self.assertEqual(sch["properties"]["reasons"]["maxItems"], 12)
        codes = sch["properties"]["reasons"]["items"]["properties"]["code"]["enum"]
        for c in ("matches_open_ask", "recent_decision", "standing_preference",
                  "topic_support", "continuity_from_last_call", "low_relevance"):
            self.assertIn(c, codes)
        self.assertNotIn("required_recent", codes)  # code-assigned only, not a model choice

    def test_config_max_order_and_flags(self):
        cfg = json.loads((Path(C.__file__).parent / "cortex_config.json").read_text())
        self.assertEqual(cfg["max_order"], 12)
        self.assertTrue(cfg["require_reason"])
        self.assertTrue(cfg["require_recent_when_present"])
        self.assertFalse(cfg["shadow_enabled_live"])
        self.assertFalse(cfg["use_for_live_packets"])

    def test_compression_lexical_check(self):
        src = "- Rolling summary layers loaded; rewrite every ten exchanges was not run because no 8-hex id existed until hang-up, at 8:50 PM."
        self.assertTrue(C.lexical_check(src, "Rolling layers loaded; rewrite was run at 8:50 PM."))  # lost negation
        self.assertEqual(C.lexical_check("- Phase A not live, cap 8,000.", "Phase A not live; cap 8,000."), [])

    def test_bad_compression_replaced_by_verbatim(self):
        pool = self.pool()
        w = next(l for l in pool if l.source == "where_we_are" and not l.drayden and l.tokens > 40)
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(
            pick([w.id], compress=[{"id": w.id, "text": "Rolling layers rewritten mid-call."}])))
        self.assertNotIn(w.id, res.compressed)
        self.assertIn(w.text, res.text)

    def test_over_cap_falls_back(self):
        lev = LV.set_lever(LEV, "total_cap_tokens", 1000)
        res, _, _ = C.shadow_build("ask", SRC, lev, caller=fake({"order": [], "compress": [], "tone": ""}))
        self.assertEqual(res.used, "fallback")
        self.assertFalse(res.checks["under_cap"])

    def test_shadow_flag_default_off(self):
        cfg = json.loads((Path(C.__file__).parent / "cortex_config.json").read_text())
        self.assertFalse(cfg["shadow_enabled_live"])
        self.assertFalse(cfg["use_for_live_packets"])

    def test_deterministic_packet_unchanged(self):
        before = LV.build_packet("ask", LEV, SRC).payload
        C.shadow_build("ask", SRC, LEV, caller=fake(pick([])))
        self.assertEqual(before, LV.build_packet("ask", LEV, SRC).payload)

    def test_pick_without_reason_falls_back(self):
        w = next(l.id for l in self.pool() if l.source == "where_we_are")
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(
            {"order": [w], "reasons": [], "compress": [], "tone": ""}))
        self.assertEqual(res.used, "fallback")
        self.assertTrue(any("reason" in r for r in res.reasons))
        self.assertFalse(res.checks["picks_have_reasons"])

    def test_invalid_reason_falls_back(self):
        w = next(l.id for l in self.pool() if l.source == "where_we_are")
        rec = [l.id for l in self.pool() if l.source == "recent_turns"][-1]
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(
            {"order": [w, rec],
             "reasons": [{"id": w, "code": "not_a_reason"}, {"id": rec, "code": "matches_open_ask"}],
             "compress": [], "tone": ""}))
        self.assertEqual(res.used, "fallback")
        self.assertTrue(any("reason" in r for r in res.reasons))

    def test_valid_reasons_accepted(self):
        w = next(l.id for l in self.pool() if l.source == "where_we_are")
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(pick([w])))
        self.assertEqual(res.used, "cortex", res.reasons)
        self.assertTrue(res.checks["picks_have_reasons"])
        self.assertTrue(res.pick_reasons)
        self.assertTrue(all(p["code"] in C.CFG["reason_codes"] or p["by"] == "code" for p in res.pick_reasons))

    def test_order_over_12_falls_back(self):
        ids = [l.id for l in self.pool() if l.source != "epicenter"][:13]
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(
            {"order": ids, "reasons": [{"id": i, "code": "matches_open_ask"} for i in ids],
             "compress": [], "tone": ""}))
        self.assertEqual(res.used, "fallback")
        self.assertTrue(any("max is 12" in r for r in res.reasons))

    def test_missing_recent_inserted_by_code(self):
        w = next(l.id for l in self.pool() if l.source == "where_we_are")
        rec = [l.id for l in self.pool() if l.source == "recent_turns"]
        self.assertTrue(rec)
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(
            {"order": [w], "reasons": [{"id": w, "code": "matches_open_ask"}], "compress": [], "tone": ""}))
        self.assertEqual(res.used, "cortex", res.reasons)
        self.assertTrue(any(i in rec for i in res.included_ids), res.included_ids)
        self.assertTrue(any("required recent turn" in f for f in res.flags))
        self.assertTrue(res.checks["recent_present_when_available"])
        self.assertTrue(any(p["code"] == "required_recent" and p["by"] == "code" for p in res.pick_reasons))

    def test_model_cannot_use_code_only_reason(self):
        w = next(l.id for l in self.pool() if l.source == "where_we_are")
        rec = [l.id for l in self.pool() if l.source == "recent_turns"][-1]
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(
            {"order": [w, rec],
             "reasons": [{"id": w, "code": "required_recent"}, {"id": rec, "code": "matches_open_ask"}],
             "compress": [], "tone": ""}))
        self.assertEqual(res.used, "fallback")
        self.assertTrue(any("reason" in r for r in res.reasons))


if __name__ == "__main__":
    unittest.main()
