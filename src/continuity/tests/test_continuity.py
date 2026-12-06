#!/usr/bin/env python3
"""Tests for the continuity layer (jobs/continuity). Plain unittest; no pytest needed.
Run: python3 /workspace/iris/jobs/continuity/tests/test_continuity.py -v
Every test works in a temporary tree (CONTINUITY_ROOT); the live ai-memory is never touched."""
import hashlib, json, os, subprocess, sys, tempfile, textwrap, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # jobs/continuity
OPENTRAIN = HERE.parent.parent                         # /workspace/iris
PY = sys.executable

LOG = """# Call capture log (Grok Bot)
# Started 2026-11-17 12:13:01 AM MST
2026-11-17 12:13:07 AM MST  You: Are you there?
2026-11-17 12:33:18 AM MST  Bot: Talk soon.
# Ended 2026-11-17 12:33:47 AM MST
"""
SUMMARY = """
## call-2026-11-16-13.txt | 2026-11-16 11:47:28 PM MST to 2026-11-17 12:01:18 AM MST
- Source: transcripts/raw/call-2026-11-16-13.txt | sha256 x | 1 bytes | final

**Intent:** Late call (call f32fc3a5). Tested things.
**Decisions:**
- Replay rule adopted and amended, 11:54:04–11:57:04: restate the last full turn.
- Present-shape layer, 11:57:12–11:59:29: a short working layer.
**Open threads:**
- Test the replay rule at the next call start.
- Replay guards proposed, not built.
**Personal/contentious:** none.

---
"""


def sh(b):
    return hashlib.sha256(b).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.mem = self.t / "ai-memory"; self.hot = self.mem / "hot"; self.tr = self.mem / "transcripts"
        for d in (self.hot, self.tr / "raw", self.tr / "summaries"):
            d.mkdir(parents=True)
        (self.tr / "raw" / "call-2026-11-17-01.txt").write_text(LOG)
        (self.tr / "raw" / "call-2026-11-16-13.txt").write_text("x\n")
        rows = [{"filename": "raw/call-2026-11-12-10.txt", "name": "call-2026-11-12-10.txt", "kind": "final",
                 "call_start": "2026-11-12 8:00:00 PM MST", "call_end": "2026-11-12 8:30:00 PM MST", "sha256": "0"},
                {"filename": "raw/call-2026-11-16-13.txt", "name": "call-2026-11-16-13.txt", "kind": "final",
                 "call_start": "2026-11-16 11:47:28 PM MST", "call_end": "2026-11-17 12:01:18 AM MST", "sha256": sh(b"x\n")},
                {"filename": "raw/call-2026-11-17-01.txt", "name": "call-2026-11-17-01.txt", "kind": "final",
                 "call_start": "2026-11-17 12:13:07 AM MST", "call_end": "2026-11-17 12:33:18 AM MST", "sha256": sh(LOG.encode()), "bytes": len(LOG.encode())}]
        (self.tr / "MANIFEST.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        (self.tr / "summaries" / "SUMMARIES.md").write_text("# Summaries\n" + SUMMARY)
        self.core = self.mem / "IDENTITY_CORE.md"; self.core.write_text("core\n")
        (self.mem / "core_files_manifest.json").write_text(json.dumps({"files": [{"name": "IDENTITY_CORE.md", "box_path": str(self.core)}]}))
        (self.hot / "present_shape.md").write_text("## PRESENT SHAPE\n# Updated at close-out of call f32fc3a5.\n")
        (self.hot / "standing_goals.md").write_text("# STANDING GOALS\nStatus: DRAFT for Drayden to confirm.\n\n## Draft items\n- one\n- two\n")
        (self.hot / "context_map.json").write_text(json.dumps({"entries": [{"id": "cm40", "moment": "decision", "topic": "close of call flag",
            "alts": ["thread broke"], "file": "call-2026-11-17-01.txt", "lines": [3, 3], "anchor": "Are you there?"}]}))
        self.env = dict(os.environ, CONTINUITY_ROOT=str(self.t))

    def run_tool(self, script, *args, ok=True):
        r = subprocess.run([PY, str(HERE / script), *args], env=self.env, capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def py(self, code, ok=True):
        r = subprocess.run([PY, "-c", textwrap.dedent(code)], env=self.env, capture_output=True, text=True, cwd=str(HERE))
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r


class CloseFlag(Base):
    def test_set_from_ended_line_and_render(self):
        r = self.run_tool("close_flag.py", "set", "--call-id", "752fb9e4", "--log", "call-2026-11-17-01.txt")
        d = json.loads((self.hot / "last_call_closed.json").read_text())
        self.assertEqual(d["ended_at"], "2026-11-17 12:33:47 AM MST")
        self.assertEqual(d["call_id"], "752fb9e4")
        self.assertIn("Thread broke here", d["note"])
        line = self.run_tool("close_flag.py", "line").stdout.strip()
        self.assertTrue(line.startswith("# PREVIOUS CALL ENDED: call 752fb9e4 ended 2026-11-17 12:33 AM MST"), line)
        self.assertIn("not mid-breath", line); self.assertIn("acknowledge the gap, then resume", line)
        self.assertLessEqual(len(line.encode()), 400)

    def test_bad_id_and_missing_end_refused(self):
        r = self.run_tool("close_flag.py", "set", "--call-id", "XYZ", "--log", "call-2026-11-17-01.txt", ok=False)
        self.assertNotEqual(r.returncode, 0); self.assertIn("REFUSED", r.stdout + r.stderr)
        r = self.run_tool("close_flag.py", "set", "--call-id", "abcdef12", "--log", "call-2099-01-01-01.txt", ok=False)
        self.assertIn("no end time", r.stdout + r.stderr)
        self.assertFalse((self.hot / "last_call_closed.json").exists())


class Guard(Base):
    def test_refusals(self):
        r = self.py(f"""
            import continuity_common as cc
            from pathlib import Path
            out = []
            for p in [{str(self.core)!r}, {str(self.tr / 'raw' / 'call-2026-11-17-01.txt')!r},
                      {str(self.tr / 'summaries' / 'SUMMARIES.md')!r}, {str(self.hot / 'standing_goals.md')!r},
                      {str(self.hot / 'present_shape.md')!r}]:
                try:
                    cc.safe_write(p, 'x', 100); out.append('WROTE ' + p)
                except SystemExit as e:
                    out.append(str(e))
            try:
                cc.safe_write(cc.REACH, 'y' * 200, 100); out.append('WROTE over cap')
            except SystemExit as e:
                out.append(str(e))
            print('\\n'.join(out))
        """)
        self.assertNotIn("WROTE", r.stdout)
        self.assertIn("core identity file", r.stdout); self.assertIn("under transcripts", r.stdout)
        self.assertIn("not one of Iris's continuity working files", r.stdout); self.assertIn("> cap 100", r.stdout)
        self.assertEqual(self.core.read_text(), "core\n")


class Topics(Base):
    def test_build_find_and_manual_kept(self):
        self.run_tool("topics_index.py", "build")
        out = self.run_tool("topics_index.py", "find", "replay", "rule").stdout
        self.assertIn("Replay rule adopted and amended", out); self.assertIn("f32fc3a5", out)
        self.assertIn("SUMMARIES.md ## call-2026-11-16-13.txt", out)
        out = self.run_tool("topics_index.py", "find", "thread", "broke").stdout
        self.assertIn("close of call flag", out); self.assertIn("call-2026-11-17-01.txt:3-3", out)
        self.run_tool("topics_index.py", "add", "Hybrid memory weighting", "--gist", "distance times importance", "--call", "call-2026-11-17-01.txt")
        self.run_tool("topics_index.py", "build")
        out = self.run_tool("topics_index.py", "find", "hybrid", "memory").stdout
        self.assertIn("Hybrid memory weighting", out)
        d = json.loads((self.mem / "topics_index.json").read_text())
        e = next(x for x in d["entries"] if x["key"].startswith("replay rule adopted"))
        self.assertEqual(e["first_call"], "call-2026-11-16-13.txt"); self.assertEqual(e["last_call"], "call-2026-11-16-13.txt")


class Weights(Base):
    CODE = """
        import memory_weight as mw, continuity_common as cc
        from datetime import datetime, timedelta
        now = datetime.fromisoformat('2026-11-17T01:00:00-07:00')
        def e(at, imp, set_at=None):
            return {'id': 'x', 'topic': 't', 'text': 'v', 'gist': 'g', 'at': at, 'importance': imp,
                    'importance_at': set_at or at, 'importance_by': 'test'}
        rows = cc.finals()
    """

    def test_gradient_override_decay(self):
        r = self.py(self.CODE + """
        near = mw.assess(e('2026-11-17T00:50:00-07:00', 0.1), rows, now)
        far_low = mw.assess(e('2026-10-01T12:00:00-07:00', 0.1), rows, now)
        far_high = mw.assess(e('2026-10-01T12:00:00-07:00', 0.9, '2026-11-17T00:00:00-07:00'), rows, now)
        far_mid = mw.assess(e('2026-10-01T12:00:00-07:00', 0.5, '2026-11-17T00:00:00-07:00'), rows, now)
        print(near['steps'], far_low['steps'], far_high['steps'], far_mid['steps'], far_low['calls'])
        costs = [mw.assess(e(f'2026-11-{d:02d}T12:00:00-07:00', 0.1), rows, now)['cost'] for d in (16, 12, 5, 1)]
        print(costs == sorted(costs), costs)
        half = mw.effective_importance(e('2026-08-19T01:00:00-07:00', 0.8), now)
        print(round(half, 3))
        """)
        a, b, c, d, calls = r.stdout.split("\n")[0].split()
        self.assertEqual((a, b, c, d), ("0", "3", "1", "2")); self.assertEqual(calls, "3")
        self.assertTrue(r.stdout.split("\n")[1].startswith("True"))
        self.assertEqual(r.stdout.split("\n")[2], "0.4")  # 90 days = one half-life: 0.8 -> 0.4

    def test_add_bump_render_and_caps(self):
        # Stage 1, 2026-11-24: the memory's time is set one hour before the run, not the fixed
        # 2026-11-16 11:57 PM MST. render has no --at, so a fixed date drifted out of focus
        # (D >= 1 after about 2026-11-21 5:00 PM MST) and the verbatim check failed by date alone.
        from datetime import datetime, timedelta
        recent = (datetime.now().astimezone() - timedelta(hours=1)).isoformat(timespec="seconds")
        self.run_tool("memory_weight.py", "add", "replay_rule", "--topic", "Replay rule", "--text", "Restate the last full turn.",
                      "--gist", "restate", "--at", recent, "--importance", "0.85")
        r = self.run_tool("memory_weight.py", "add", "big", "--topic", "t", "--text", "x" * 700, "--gist", "g",
                          "--at", recent, ok=False)
        self.assertIn("REFUSED", r.stdout + r.stderr)
        r = self.run_tool("memory_weight.py", "bump", "replay_rule", "1.5", ok=False); self.assertIn("between 0 and 1", r.stdout + r.stderr)
        self.run_tool("memory_weight.py", "bump", "replay_rule", "0.95", "--note", "Drayden test")
        d = json.loads((self.mem / "memory_weights.json").read_text())
        self.assertEqual(d["entries"][0]["importance"], 0.95); self.assertEqual(d["entries"][0]["importance_by"], "Drayden")
        self.run_tool("memory_weight.py", "render")
        f = (self.hot / "memory_focus.md").read_text()
        self.assertIn("[replay_rule] Restate the last full turn.", f)
        self.run_tool("memory_weight.py", "decay")


class BetweenCalls(Base):
    def test_run_writes_only_own_files(self):
        self.run_tool("close_flag.py", "set", "--call-id", "752fb9e4", "--log", "call-2026-11-17-01.txt")
        protected = [self.core, self.hot / "standing_goals.md", self.hot / "present_shape.md",
                     self.tr / "summaries" / "SUMMARIES.md", self.tr / "MANIFEST.jsonl", self.tr / "raw" / "call-2026-11-17-01.txt"]
        before = {p: sh(p.read_bytes()) for p in protected}
        self.run_tool("between_calls.py", "run")
        self.assertEqual(before, {p: sh(p.read_bytes()) for p in protected})
        notes = (self.hot / "reach_notes.md").read_text()
        self.assertIn("call 752fb9e4 ended 2026-11-17 12:33:47 AM MST", notes)
        self.assertIn("present_shape.md may be stale", notes)     # names f32fc3a5, last closed is 752fb9e4
        self.assertIn("2 items, DRAFT awaiting Drayden", notes)
        self.assertIn("Test the replay rule at the next call start", notes)
        self.assertLessEqual(len(notes.encode()), 1536)
        for f in ("topics_index.json", "continuity_runs.jsonl"):
            self.assertTrue((self.mem / f).exists(), f)


class HotStart(Base):
    DRIVER = """
        import sys; sys.path.insert(0, {ot!r})
        import hot_tables as h
        from pathlib import Path
        h.HOT = Path({hot!r})
        h.build()
    """

    def build(self, ok=True):
        return self.py(self.DRIVER.format(ot=str(OPENTRAIN), hot=str(self.hot)), ok=ok)

    def test_flag_and_continuity_rendered(self):
        (self.hot / "pointers.json").write_text(json.dumps({"entries": [{"n": "core_identity", "kind": "core", "v": "core file"},
                                                                       {"n": "where", "kind": "path", "v": "x"}]}))
        self.run_tool("close_flag.py", "set", "--call-id", "752fb9e4", "--log", "call-2026-11-17-01.txt")
        self.run_tool("topics_index.py", "build")
        self.build()
        t = (self.hot / "HOT_START.txt").read_text()
        i_core, i_flag, i_paths = t.find("## CORE IDENTITY"), t.find("# PREVIOUS CALL ENDED: call 752fb9e4"), t.find("## PATHS")
        i_start = t.find("## START HERE")
        # SHL-001 order: close flag, START HERE, ..., CORE IDENTITY pointers, ..., PATHS
        self.assertTrue(0 <= i_flag < i_start < i_core < i_paths, (i_flag, i_start, i_core, i_paths))
        self.assertIn("## CONTINUITY", t); self.assertIn("standing goals (Drayden's; 2 items, DRAFT, unconfirmed)", t)
        self.assertIn("topics_index.py find", t)

    def test_built_file_fits_one_read(self):
        self.build()
        t = (self.hot / "HOT_START.txt").read_text()
        rendered = sum(len(f"{i:6d}|".encode()) + len(l.encode()) + 1 for i, l in enumerate(t.splitlines(), 1))
        self.assertLessEqual(len(t.encode()), 13000)
        self.assertLessEqual(rendered, 13800)

    def test_refuses_when_rendered_size_over_read_limit(self):
        self.build()
        first = (self.hot / "HOT_START.txt").read_bytes()
        (self.hot / "where_we_are.md").write_text("## WHERE WE ARE\n" + "".join("- x\n" for _ in range(2400)))  # ~9.6 KB raw, far over in rendered bytes
        r = self.build(ok=False)
        self.assertIn("rendered bytes", r.stdout + r.stderr)
        self.assertEqual((self.hot / "HOT_START.txt").read_bytes(), first)

    def test_refuses_over_cap(self):
        self.build()
        first = (self.hot / "HOT_START.txt").read_bytes()
        (self.hot / "where_we_are.md").write_text("x" * 17000)
        # 2026-11-28 load-in redesign: HOT_START embeds main_thread.md instead of where_we_are.md
        (self.hot / "main_thread.md").write_text("x" * 17000)
        r = self.build(ok=False)
        self.assertNotEqual(r.returncode, 0); self.assertIn("REFUSED: HOT_START would be", r.stdout + r.stderr)
        self.assertEqual((self.hot / "HOT_START.txt").read_bytes(), first)


class ArchiveSummarySetsFlag(Base):
    def test_summary_sets_flag(self):
        sfile = self.t / "s.txt"
        sfile.write_text("**Intent:** test (call 752fb9e4).\n**Decisions:** none\n**Open threads:** none\n**Feel of the call:** none\n**Side conversations:** none\n**Personal/contentious:** none\n")
        r = self.py(f"""
            import sys; sys.path.insert(0, {str(OPENTRAIN)!r})
            import archive_call as a
            from pathlib import Path
            a.ROOT = Path({str(self.tr)!r}); a.RAW = a.ROOT / 'raw'; a.MANIFEST = a.ROOT / 'MANIFEST.jsonl'
            a.SUMMARIES = a.ROOT / 'summaries' / 'SUMMARIES.md'
            a.summary('call-2026-11-17-01.txt', {str(sfile)!r})
        """)
        self.assertIn("CLOSE FLAG SET: call 752fb9e4 ended 2026-11-17 12:33:47 AM MST", r.stdout)
        self.assertIn("## call-2026-11-17-01.txt |", (self.tr / "summaries" / "SUMMARIES.md").read_text())


if __name__ == "__main__":
    unittest.main()
