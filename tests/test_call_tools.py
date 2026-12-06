import importlib, json, os, subprocess, sys, tempfile, unittest
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def env(tmp):
    e = dict(os.environ, CALL_VOICE_DIR=f"{tmp}/vc", CALL_CAPTURE_DIR=f"{tmp}/cap", CALL_TIMELINE_DIR=f"{tmp}/tl", CALL_BASE=tmp)
    return e
def run(script, args, tmp):
    return subprocess.run([sys.executable, os.path.join(HERE, "core", script)] + args, env=env(tmp), capture_output=True, text=True)
class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for d in ("vc", "cap", "tl"): os.makedirs(f"{self.tmp}/{d}")
        st = 1793576451436  # 2026-11-01 16:40 MST
        turns = [{"speaker": "user" if i % 2 == 0 else "assistant", "text": f"turn {i} about resume" if i % 2 == 0 else f"reply {i}", "atMs": st + i * 1000} for i in range(8)]
        json.dump({"callId": "call-aaaa1111-0000", "startedAtMs": st, "endedAtMs": st + 9000, "ending": "hung-up", "turns": turns,
                   "nudges": [{"request": "Find resume tips"}]}, open(f"{self.tmp}/vc/call-aaaa1111-0000.json", "w"))
        lines = [{"type": "item", "time": "2026-11-01 16:52:13 MST", "entry_id": "x1", "role": "user", "kind": "relay", "text": "Check bbbb2222 photo"},
                 {"type": "item", "time": "2026-11-01 16:52:16 MST", "entry_id": "x2", "role": "assistant", "kind": "reply", "text": "Got it"}]
        open(f"{self.tmp}/cap/day-2026-11-01.jsonl", "w").write("\n".join(json.dumps(l) for l in lines) + "\n")
        open(f"{self.tmp}/Call Transcript.txt", "w").write("")
    # 2026-11-18: call_handoff.py was retired from the end-of-call path on 2026-11-15 (lean-out Part A); these tests exercise the kept legacy path.
    def test_handoff_file_prefix_both(self):
        for cid in ("aaaa1111-0000", "call-aaaa1111-0000"):
            r = run("call_handoff.py", ["--legacy", cid], self.tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            line = r.stdout.strip()
            self.assertTrue(line.startswith("Last call 2026-11-01 04:40 PM MST:"), line)
            self.assertLess(len(line), 400); self.assertIn("resume", line)
        md = open(f"{self.tmp}/handoff/last_call_handoff.md").read()
        self.assertIn("hung-up", md); self.assertIn("1. [04:40:58 PM MST] GROK BOT: reply 7", md)
        self.assertNotIn("turn 0 about", md); self.assertIn("Find resume tips", md)
        self.assertTrue(os.path.exists(f"{self.tmp}/handoff/handoff-aaaa1111-0000.md"))
    def test_handoff_fallback(self):
        r = run("call_handoff.py", ["--legacy", "bbbb2222"], self.tmp)
        self.assertIn("call file missing", r.stdout)
        self.assertIn("CALL FILE MISSING: built from live-capture", open(f"{self.tmp}/handoff/handoff-bbbb2222.md").read())
    def test_gap(self):
        r = run("call_gap_check.py", ["--date", "2026-11-01"], self.tmp)
        self.assertEqual(r.returncode, 0)
        rep = open(f"{self.tmp}/handoff/gap-report-2026-11-01.md").read()
        self.assertIn("(a) Seen live with no call file: 1", rep)
        # Updated 2026-11-15 (directed by Drayden, call 0ed19198): heading renamed on 2026-11-12 when Call Transcript.txt was retired; (b) now reads the ledger.
        self.assertIn("(b) Call files not yet recorded in the ledger (Call Transcript.txt is retired): 1", rep)
        os.makedirs(f"{self.tmp}/ai-memory", exist_ok=True)
        open(f"{self.tmp}/ai-memory/calls_ledger.jsonl", "w").write(json.dumps({"callId": "call-aaaa1111-0000"}) + "\n")
        run("call_gap_check.py", ["--date", "2026-11-01"], self.tmp)
        self.assertIn("(b) Call files not yet recorded in the ledger (Call Transcript.txt is retired): 0", open(f"{self.tmp}/handoff/gap-report-2026-11-01.md").read())
    def test_gap_bad_date_exit0(self):
        self.assertEqual(run("call_gap_check.py", ["--date", "nope"], self.tmp).returncode, 0)
if __name__ == "__main__": unittest.main()
