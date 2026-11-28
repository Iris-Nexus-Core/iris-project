"""GUARDRAILS.md is a load-time artifact (added 2026-11-27, Drayden, call 36357d6c): always present, verbatim,
rendered first, never trimmed or dropped by any lever or cap; its hash matches the file and the core_gate manifest;
where_we_are carries a pointer, not the consent/guardrail lines."""
import hashlib, json, sys, unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import context_packager as cp
from context_packager import levers as L
from test_levers import SRC, GUARD, lev

IRIS = HERE.parents[2]
LIVE_G = IRIS / "ai-memory" / "GUARDRAILS.md"
POINTER = "Guardrails and Guest's consent: ai-memory/GUARDRAILS.md (locked, load-time)."
sha = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()


class TestLoadTime(unittest.TestCase):
    def _all_levers_hostile(self):
        l = lev()
        l["pinned_notes"] = {"include": False, "cap_tokens": 1}
        l["recent_words_tokens"] = 0
        l["identity_core_richness"] = {"mode": "minimal", "cap_tokens": 5}
        l["active_turn_extras"] = {k: {"include": False, "cap_tokens": 1} for k in ("epicenter", "where_we_are", "present_shape")}
        l["rolling_summary"] = {"include": False, "cap_tokens": 1}
        l["total_cap_tokens"] = 1
        return l

    def test_verbatim_under_default_levers(self):
        pk = L.build_packet("hi", lev(), SRC)
        g = next(p for p in pk.pieces if p.name == "guardrails")
        self.assertEqual(g.text, GUARD); self.assertTrue(g.load_time); self.assertFalse(g.truncated)
        self.assertIn(GUARD, pk.payload)

    def test_verbatim_under_hostile_levers_and_tiny_cap(self):
        for fmt in ("chat_window", "api"):
            pk = L.build_packet("hi", self._all_levers_hostile(), SRC, fmt=fmt)
            names = [p.name for p in pk.pieces]
            self.assertIn("guardrails", names); self.assertIn("identity_core", names)
            self.assertEqual(next(p for p in pk.pieces if p.name == "guardrails").text, GUARD)
            body = pk.payload if fmt == "chat_window" else "\n".join(m["content"] for m in pk.payload)
            self.assertIn(GUARD, body)

    def test_total_cap_8000_keeps_guardrails_and_drops_only_per_turn(self):
        l = lev(); l["total_cap_tokens"] = 8000
        big = dict(SRC); big["pinned"] = "# PINNED\n" + "\n".join("- p " + "x " * 60 for _ in range(200))
        l["pinned_notes"]["cap_tokens"] = 6000
        pk = L.apply_levers(l, big)
        self.assertEqual(next(p for p in pk if p.name == "guardrails").text, GUARD)
        self.assertEqual([p.name for p in pk[:2]], ["identity_core", "guardrails"])
        self.assertTrue(all(p.load_time for p in pk[:2]))

    def test_rendered_first_in_both_formats(self):
        pk = L.build_packet("hi", lev(), SRC)
        txt = pk.payload
        self.assertLess(txt.index("=== LOAD-TIME"), txt.index("=== PER-TURN"))
        self.assertLess(txt.index("# GUARDRAILS"), txt.index("=== PER-TURN"))
        self.assertLess(txt.index("# IDENTITY_CORE"), txt.index("# GUARDRAILS"))
        api = L.build_packet("hi", lev(), SRC, fmt="api").payload
        first = api[0]["content"]
        self.assertLess(first.index("# IDENTITY_CORE"), first.index("# GUARDRAILS"))
        self.assertLess(first.index("# GUARDRAILS"), first.index("# PINNED"))

    def test_missing_guardrails_refuses(self):
        s = dict(SRC); s["guardrails"] = ""
        with self.assertRaises(cp.GuardrailsMissing):
            L.build_packet("hi", lev(), s)
        with self.assertRaises(cp.GuardrailsMissing):
            cp.build("x", root=Path("/nonexistent-root-for-test"))

    def test_old_build_never_drops_load_time(self):
        pkg = cp.build("x", root=HERE / "fixtures" / "memory", token_budget=1)
        names = [p.name for p in pkg.pieces]
        self.assertIn("guardrails", names); self.assertIn("identity_core", names)
        self.assertEqual(next(p for p in pkg.pieces if p.name == "guardrails").text,
                         (HERE / "fixtures" / "memory" / "ai-memory" / "GUARDRAILS.md").read_text(encoding="utf-8"))

    def test_meta_hash_matches_text(self):
        pk = L.build_packet("hi", lev(), SRC)
        self.assertEqual(pk.meta["guardrails_sha256"], sha(GUARD))


@unittest.skipUnless(LIVE_G.is_file(), "live GUARDRAILS.md not on this machine")
class TestLiveFiles(unittest.TestCase):
    def test_live_packet_carries_file_verbatim(self):
        raw = LIVE_G.read_text(encoding="utf-8")
        pk = L.build_packet("hi", lev(), L.load_sources())
        g = next(p for p in pk.pieces if p.name == "guardrails")
        self.assertEqual(g.text, raw)
        self.assertEqual(pk.meta["guardrails_sha256"], sha(raw))
        self.assertEqual(sha(raw), hashlib.sha256(LIVE_G.read_bytes()).hexdigest())

    def test_hash_matches_core_gate_manifest(self):
        m = json.loads((IRIS / "ai-memory" / "core_files_manifest.json").read_text(encoding="utf-8"))
        recs = m["files"] if isinstance(m, dict) and "files" in m else m
        rec = next(r for r in recs if r.get("id") == "GUARDRAILS")
        self.assertEqual(rec["sha256"], hashlib.sha256(LIVE_G.read_bytes()).hexdigest())

    def test_live_file_is_locked(self):
        self.assertEqual(LIVE_G.stat().st_mode & 0o222, 0)

    def test_where_we_are_has_pointer_and_no_guardrail_lines(self):
        wwa = (IRIS / "ai-memory" / "hot" / "where_we_are.md").read_text(encoding="utf-8")
        self.assertEqual(wwa.count(POINTER), 1)
        low = wwa.lower()
        for bad in ("speech-layer consent given", "guest_here", "do not contact personb", "do not contact persone", "ethics boundary (",
                    "no exploit code", "do not delete iriscall", "send nothing", "contact no one", "model off", "capture-fix off",
                    "cognitive-arch off", "do not assume xai terms", "bh-20 hard rule", "never interrupt drayden mid-utterance",
                    "never names a speaker it c", "power of attorney", "patent intention", "audio may leave the pc"):
            self.assertNotIn(bad, low, bad)


if __name__ == "__main__":
    unittest.main()
