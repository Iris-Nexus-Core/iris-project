import sys, unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from context_packager import levers as L, est_tokens

ID = "# IDENTITY_CORE\nIntro line.\n\n## Layer 1: Fixed values\n" + "v " * 100 + "\n\n## Layer 1a: Covenant\n" + "c " * 100 + \
     "\n\n## Layer 2: Working preferences\n" + "p " * 100 + "\n\n## Layer 3: Emerging self\n" + "e " * 100 + "\n\n## Roadmap\n" + "r " * 400
REC = "# RECENT\n\n## Last 4 turns of call x\n" + "\n".join(f"1:0{i}:00 PM Drayden: turn {i} " + "w " * 30 for i in range(4)) + \
      "\n\n## Tone moments\n- tone one " + "t " * 30
PIN = "# PINNED\n# Built\n\n" + "\n".join(f"- pinned line {i} " + "x " * 30 for i in range(10))
GUARD = "# GUARDRAILS\nGuest consent line, verbatim.\nPersonB guard: do not contact PersonB.\n  indented line kept as is  \n"
SRC = {"identity_core": ID, "guardrails": GUARD, "pinned": PIN, "epicenter": "# EPICENTER\n# Last written\nFOCUS a\nEp-01 hi", "recent_turns": REC,
       "where_we_are": "## WHERE\n### Next call\n- next\n### Open threads\n" + "\n".join(f"- thread {i} " + "y " * 30 for i in range(10)),
       "present_shape": "shape", "rolling_summary": "rolling"}


def lev():
    return {"recent_words_tokens": 1000, "pinned_notes": {"include": True, "cap_tokens": 2000},
            "identity_core_richness": {"mode": "full", "cap_tokens": None},
            "active_turn_extras": {"epicenter": {"include": True, "cap_tokens": 600}, "where_we_are": {"include": True, "cap_tokens": 3000},
                                   "present_shape": {"include": False, "cap_tokens": 300}},
            "rolling_summary": {"include": False, "cap_tokens": 500}, "total_cap_tokens": None}


class T(unittest.TestCase):
    def test_baseline_from_config_valid_and_untruncated_on_real_sizes(self):
        b = L.baseline(); L.validate(b)
        for k in ("recent_words_tokens", "pinned_notes", "identity_core_richness", "active_turn_extras"):
            self.assertIn(k, b)
        self.assertEqual(b["total_cap_tokens"], 8000)

    def test_set_lever_independent(self):
        a = lev(); b = L.set_lever(a, "pinned_notes.cap_tokens", 100)
        self.assertEqual(a["pinned_notes"]["cap_tokens"], 2000); self.assertEqual(b["pinned_notes"]["cap_tokens"], 100)
        self.assertEqual(a["identity_core_richness"], b["identity_core_richness"])
        with self.assertRaises(KeyError): L.set_lever(a, "pinned_notes.nope", 1)

    def test_validate(self):
        bad = lev(); bad["identity_core_richness"]["mode"] = "huge"
        with self.assertRaises(ValueError): L.validate(bad)

    def test_identity_modes(self):
        full = L.identity_text(ID, "full", None); con = L.identity_text(ID, "condensed", None); mn = L.identity_text(ID, "minimal", None)
        self.assertIn("## Roadmap", full); self.assertNotIn("## Roadmap", con); self.assertIn("Layer 3", con)
        self.assertIn("Layer 1a", mn); self.assertNotIn("Layer 2", mn); self.assertIn("Intro line", mn)
        self.assertLess(len(mn), len(con)); self.assertLess(len(con), len(full))

    def test_identity_cap_keeps_head(self):
        t = L.identity_text(ID, "full", 80)
        self.assertTrue(t.startswith("# IDENTITY_CORE")); self.assertIn(L.CUT, t); self.assertNotIn("Roadmap", t)

    def test_recent_keeps_newest_turns_first(self):
        t = L.recent_text(REC, 50)
        self.assertIn("turn 3", t); self.assertNotIn("turn 0", t); self.assertIn("## Last 4 turns", t)
        self.assertEqual(L.recent_text(REC, 0), ""); self.assertEqual(L.recent_text(REC, 5000), REC)

    def test_pinned_keeps_newest(self):
        t = L._tail_lines(PIN, 120)
        self.assertIn("pinned line 9", t); self.assertNotIn("pinned line 0", t); self.assertTrue(t.startswith("# PINNED"))

    def test_levers_off(self):
        l = lev(); l["pinned_notes"]["include"] = False; l["recent_words_tokens"] = 0; l["active_turn_extras"]["epicenter"]["include"] = False
        names = [p.name for p in L.apply_levers(l, SRC)]
        self.assertEqual(names, ["identity_core", "guardrails", "where_we_are"])

    def test_one_lever_changes_only_its_section(self):
        a = {p.name: p.tokens for p in L.apply_levers(lev(), SRC)}
        b = {p.name: p.tokens for p in L.apply_levers(L.set_lever(lev(), "active_turn_extras.where_we_are.cap_tokens", 30), SRC)}
        self.assertLess(b["where_we_are"], a["where_we_are"])
        for k in a:
            if k != "where_we_are": self.assertEqual(a[k], b[k])

    def test_total_cap_drops_lowest_priority_whole(self):
        l = lev(); l["total_cap_tokens"] = 700
        pk = L.apply_levers(l, SRC)
        lt = sum(p.tokens for p in pk if p.load_time)
        self.assertLessEqual(sum(p.tokens for p in pk if not p.load_time), max(0, 700 - lt))
        self.assertEqual([p.name for p in pk[:2]], ["identity_core", "guardrails"])

    def test_build_packet_formats(self):
        pk = L.build_packet("hello", lev(), SRC, fmt="api")
        self.assertEqual(pk.payload[-1], {"role": "user", "content": "hello"})
        pk = L.build_packet("hello", lev(), SRC)
        self.assertTrue(pk.payload.endswith("hello")); self.assertIn("present_shape", pk.dropped)


if __name__ == "__main__":
    unittest.main()
