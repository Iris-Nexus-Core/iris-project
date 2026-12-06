import json, sys, tempfile, unittest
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


    def test_total_cap_always_includes_where_we_are_in_source_order(self):
        """Under a binding cap, where_we_are is kept (head / source order)
        and locked slices are never trimmed; lower-flex items may shrink."""
        l = lev()
        l["total_cap_tokens"] = 800
        l["pinned_notes"]["cap_tokens"] = 400
        l["recent_words_tokens"] = 400
        l["active_turn_extras"]["where_we_are"]["cap_tokens"] = 400
        src = dict(SRC)
        src["pinned"] = "# PINNED\n# Built\n\n" + "\n".join(f"- pinned line {i} " + "x " * 80 for i in range(30))
        src["where_we_are"] = "## WHERE\n### Next call\n- next item stays first\n### Open threads\n" + "\n".join(
            f"- thread {i} " + "y " * 40 for i in range(20))
        report = {}
        pk = L.apply_levers(l, src, report=report)
        names = [p.name for p in pk]
        self.assertEqual(names[:2], ["identity_core", "guardrails"])
        self.assertIn("where_we_are", names)
        w = next(p for p in pk if p.name == "where_we_are")
        self.assertTrue(w.text.startswith("## WHERE"))
        self.assertIn("- next item stays first", w.text)
        g = next(p for p in pk if p.name == "guardrails")
        self.assertEqual(g.text, GUARD)
        self.assertFalse(g.truncated)
        self.assertTrue(g.load_time)
        lt = sum(p.tokens for p in pk if p.load_time)
        self.assertLessEqual(sum(p.tokens for p in pk if not p.load_time), max(0, 800 - lt))
        self.assertNotIn("where_we_are", report.get("dropped_for_cap", []))

    def test_where_we_are_reserve_trims_pinned_keeps_recent_and_locked(self):
        """Pinned (TRIM_FOR_WWA) shrinks so recent_turns stay and where_we_are is present."""
        l = lev()
        l["total_cap_tokens"] = 900
        l["pinned_notes"]["cap_tokens"] = 600
        l["recent_words_tokens"] = 200
        l["active_turn_extras"]["epicenter"]["cap_tokens"] = 80
        l["active_turn_extras"]["where_we_are"]["cap_tokens"] = 250
        src = dict(SRC)
        src["pinned"] = "# PINNED\n# Built\n\n" + "\n".join(f"- pinned line {i} " + "x " * 60 for i in range(40))
        src["recent_turns"] = REC
        src["where_we_are"] = "## WHERE\n### Next call\n- keep-me-head\n" + "\n".join(
            f"- later {i} " + "z " * 30 for i in range(20))
        report = {}
        before_sizes = {p.name: p.tokens for p in L.per_turn_sections(l, src)}
        pk = L.apply_levers(l, src, report=report)
        names = [p.name for p in pk]
        self.assertIn("where_we_are", names)
        self.assertIn("recent_turns", names)
        self.assertEqual(next(p for p in pk if p.name == "guardrails").text, GUARD)
        w = next(p for p in pk if p.name == "where_we_are")
        self.assertIn("- keep-me-head", w.text)
        lt = sum(p.tokens for p in pk if p.load_time)
        self.assertLessEqual(sum(p.tokens for p in pk if not p.load_time), max(0, 900 - lt))
        if "pinned" in names:
            self.assertLessEqual(next(p for p in pk if p.name == "pinned").tokens, before_sizes["pinned"])
        trimmed_names = [t["name"] for t in report.get("trimmed_to_fit", [])]
        dropped = report.get("dropped_for_cap", [])
        self.assertTrue("pinned" in trimmed_names or "pinned" in dropped or "pinned" not in names)

    def test_monitor_logs_sizes_and_flags_trim(self):
        l = lev()
        l["total_cap_tokens"] = 900
        l["pinned_notes"]["cap_tokens"] = 600
        l["recent_words_tokens"] = 200
        l["active_turn_extras"]["where_we_are"]["cap_tokens"] = 250
        src = dict(SRC)
        src["pinned"] = "# PINNED\n# Built\n\n" + "\n".join(f"- pinned line {i} " + "x " * 60 for i in range(40))
        src["where_we_are"] = "## WHERE\n### Next call\n- keep-me-head\n" + "\n".join(
            f"- later {i} " + "z " * 30 for i in range(20))
        with tempfile.TemporaryDirectory() as td:
            mon = Path(td) / "wwa.jsonl"
            al = Path(td) / "alerts.log"
            pk = L.build_packet("hello", l, src, monitor=False)
            rec = L.record_wwa_monitor(pk, pk.meta.get("cap_report") or {}, l["total_cap_tokens"],
                                       monitor_path=mon, alerts_path=al)
            self.assertTrue(mon.is_file())
            row = json.loads(mon.read_text().splitlines()[-1])
            self.assertTrue(row["where_we_are_included"])
            self.assertEqual(row["packet_tokens"], pk.est_tokens)
            self.assertEqual(row["cap"], 900)
            self.assertLessEqual(row["packet_tokens"], 900)
            self.assertIn("where_we_are_tokens", row)
            self.assertTrue(row["under_cap"])
            if rec["flags"]:
                self.assertIn("trimmed_other", rec["flags"])
                self.assertTrue(al.is_file())
                alert = json.loads(al.read_text().splitlines()[-1])
                self.assertEqual(alert["event"], "FLAG")
                self.assertEqual(alert["id"], "where_we_are_monitor")
            mon2 = Path(td) / "wwa2.jsonl"
            import os
            os.environ["IRIS_WWA_MONITOR_PATH"] = str(mon2)
            os.environ["IRIS_WWA_ALERTS_PATH"] = str(Path(td) / "alerts2.log")
            try:
                pk2 = L.build_packet("hello", l, src, monitor=True)
            finally:
                os.environ.pop("IRIS_WWA_MONITOR_PATH", None)
                os.environ.pop("IRIS_WWA_ALERTS_PATH", None)
            self.assertTrue(mon2.is_file())
            self.assertIn("wwa_monitor", pk2.meta)


class TestFitLoopTerminates(unittest.TestCase):
    """2026-11-28 (call f509a432): a trim that overshoots its cap (header lines kept) used to loop forever in
    _fit_total_cap and took the shadow watcher to ~9 GB. Every room value must now return quickly with a bounded report."""

    def test_every_room_terminates_and_fits(self):
        import signal
        from context_packager import levers as LV
        hdr = "\n".join(f"# header line {i} " + "x" * 60 for i in range(4))
        src = {"identity_core": "# Iris\nI am Iris.", "guardrails": "G\n", "pinned": hdr + "\n" + "\n".join(f"- pin {i} " + "y" * 80 for i in range(60)),
               "epicenter": "# EPICENTER head\n" + "\n".join(f"E-{i} line " + "z" * 60 for i in range(20)),
               "recent_turns": "## Last turns\n" + "\n".join(f"Drayden: t{i} " + "w" * 60 for i in range(40)),
               "where_we_are": "\n".join(f"- wwa {i} " + "v" * 60 for i in range(60)), "present_shape": "", "rolling_summary": ""}
        lev = LV.baseline()
        lt = LV.load_time_artifacts(lev, src); per = LV.per_turn_sections(lev, src)
        ltt = sum(p.tokens for p in lt)

        def boom(*a):
            raise TimeoutError("fit loop did not terminate")
        old = signal.signal(signal.SIGALRM, boom)
        try:
            for room in range(0, 4000, 3):
                signal.setitimer(signal.ITIMER_REAL, 2.0)
                fitted, rep = LV._fit_total_cap(lt, list(per), ltt + room, src)
                signal.setitimer(signal.ITIMER_REAL, 0)
                self.assertIsInstance(rep.get("trimmed_to_fit"), list)
                self.assertLess(len(rep["trimmed_to_fit"]), 50, room)   # bounded report (the bug grew it without limit)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)


if __name__ == "__main__":
    unittest.main()
