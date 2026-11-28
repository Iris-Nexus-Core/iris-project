"""closeout.py keeps guardrails/consent out of where_we_are.md (2026-11-27, Drayden, call 36357d6c)."""
import importlib.util, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
_s = importlib.util.spec_from_file_location("closeout_under_test", ROOT / "core" / "closeout.py")
C = importlib.util.module_from_spec(_s); sys.modules["closeout_under_test"] = C; _s.loader.exec_module(C)

HEAD = """## WHERE WE ARE (date, close-out of abcd1234)
### Next call
- Check the timer. Guest's speech-layer consent GIVEN 2026-11-25 (call e2489cbb). Ethics boundary holds.
- Do not contact PersonB. Do not contact persond.
- guest_here stays OFF. Model stays OFF. Do not delete IrisCall. Send nothing.
### Open threads
- [until 5:08 AM MST] ntfy quota is 0. Why: replies return HTTP 429.
"""


class TestScrub(unittest.TestCase):
    def test_guardrail_sentences_removed_and_kept_verbatim_in_removed(self):
        clean, gone = C.scrub_wwa_head(HEAD)
        low = clean.lower()
        for bad in ("consent given", "ethics boundary", "do not contact", "guest_here", "model stays off", "iriscall", "send nothing"):
            self.assertNotIn(bad, low)
        self.assertIn("- Check the timer.", clean)
        self.assertIn("ntfy quota is 0. Why: replies return HTTP 429.", clean)
        joined = "\n".join(gone)
        self.assertIn("Guest's speech-layer consent GIVEN 2026-11-25 (call e2489cbb).", joined)
        self.assertIn("Do not contact PersonB. Do not contact persond.", joined)

    def test_pointer_added_once_right_under_title(self):
        clean, _ = C.scrub_wwa_head(HEAD)
        lines = clean.split("\n")
        self.assertEqual(clean.count(C.GUARD_POINTER), 1); self.assertEqual(lines[1], C.GUARD_POINTER)

    def test_duplicate_pointers_collapsed_and_idempotent(self):
        twice = HEAD.replace("### Next call", C.GUARD_POINTER + "\n" + C.GUARD_POINTER + "\n### Next call")
        clean, _ = C.scrub_wwa_head(twice)
        self.assertEqual(clean.count(C.GUARD_POINTER), 1)
        again, gone = C.scrub_wwa_head(clean)
        self.assertEqual(again, clean); self.assertEqual(gone, [])

    def test_enriched_style_passes_through(self):
        enriched = ("## WHERE WE ARE (x)\n### Open threads\n- [resets Tue Dec 1, 8:48 AM MST] Usage is 72.2%. Why: Grok Bot stops at $0 credits.\n"
                    "- Waiting on Drayden: Phase B go. Context: touches his PC under <PC_USER>.\n")
        clean, gone = C.scrub_wwa_head(enriched)
        self.assertEqual(gone, [])
        for l in enriched.strip().split("\n")[1:]:
            self.assertIn(l, clean)

    def test_pointer_constant_is_the_agreed_line(self):
        self.assertEqual(C.GUARD_POINTER, "Guardrails and Guest's consent: ai-memory/GUARDRAILS.md (locked, load-time).")

    def test_template_documents_it(self):
        t = C.template("abcd1234")
        self.assertIn("GUARDRAILS.md", t); self.assertIn("Why:", t)


if __name__ == "__main__":
    unittest.main()
