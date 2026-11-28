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
        f = fake({"order": [], "compress": [], "tone": ""})
        C.shadow_build("ask", SRC, LEV, caller=f)
        self.assertTrue(C.prompt_has_no_locked(f.prompt, SRC))
        for ln in SRC["guardrails"].splitlines():
            if len(ln.strip()) > 40:
                self.assertNotIn(ln.strip(), f.prompt)

    def test_identity_line_copies_excluded(self):
        src = dict(SRC)
        idl = next(l for l in SRC["identity_core"].splitlines() if len(l.strip()) > 60)
        src["where_we_are"] = SRC["where_we_are"] + "\n" + idl + "\n"
        f = fake({"order": [], "compress": [], "tone": ""})
        C.shadow_build("ask", src, LEV, caller=f)
        self.assertNotIn(idl.strip(), f.prompt)
        self.assertTrue(C.prompt_has_no_locked(f.prompt, src))

    def test_locked_inserted_and_verified(self):
        pool = self.pool()
        ids = [l.id for l in pool]
        res, det, _ = C.shadow_build("ask", SRC, LEV, caller=fake({"order": ids, "compress": [], "tone": ""}))
        self.assertEqual(res.used, "cortex", res.reasons)
        for k in ("identity_sha256_match", "guardrails_sha256_match", "guardrails_bytes_in_packet",
                  "guest_consent_line_verbatim", "drayden_lines_verbatim", "under_cap"):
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
            {"order": [d.id], "compress": [{"id": d.id, "text": "he wants a thing"}], "tone": ""}))
        self.assertNotIn(d.id, res.compressed)
        self.assertTrue(any("Drayden" in f for f in res.flags))
        self.assertIn(d.text, res.text)

    def test_schema_blocks_drayden_compression(self):
        pool = self.pool()
        enum = C.schema(pool)["properties"]["compress"]["items"]["properties"]["id"]["enum"]
        for l in pool:
            if l.drayden:
                self.assertNotIn(l.id, enum)

    def test_compression_lexical_check(self):
        src = "- Rolling summary layers loaded; rewrite every ten exchanges was not run because no 8-hex id existed until hang-up, at 8:50 PM."
        self.assertTrue(C.lexical_check(src, "Rolling layers loaded; rewrite was run at 8:50 PM."))  # lost negation
        self.assertEqual(C.lexical_check("- Phase A not live, cap 8,000.", "Phase A not live; cap 8,000."), [])

    def test_bad_compression_replaced_by_verbatim(self):
        pool = self.pool()
        w = next(l for l in pool if l.source == "where_we_are" and not l.drayden and l.tokens > 40)
        res, _, _ = C.shadow_build("ask", SRC, LEV, caller=fake(
            {"order": [w.id], "compress": [{"id": w.id, "text": "Rolling layers rewritten mid-call."}], "tone": ""}))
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
        C.shadow_build("ask", SRC, LEV, caller=fake({"order": [], "compress": [], "tone": ""}))
        self.assertEqual(before, LV.build_packet("ask", LEV, SRC).payload)


if __name__ == "__main__":
    unittest.main()
