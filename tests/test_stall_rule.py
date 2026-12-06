"""Tests for stall_rule.py (build item 1, the stall rule). Temp files only;
never the real stall ledger, interruption ledger, sidecars, core files,
HOT_START, where_we_are.md, the silence-threshold folder or PC copies."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
# 2026-11-18: these tests cover the scaffold-ON code path. The master switch config/anti_interruption_scaffold.json has been OFF
# since 9:26 AM MST (Drayden, call 2de6b802), which made every scaffold test fail. Pin ON for this process and its subprocesses
# only (env override; the live config file is not touched). The OFF path is covered by jobs/anti-interruption-toggle/tests/test_scaffold_toggle.py.
os.environ["ANTI_INTERRUPTION_SCAFFOLD_ENABLED"] = "1"
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BASE = ROOT / "jobs" / "base-agent"
SCRIPT = BASE / "stall_rule.py"
SIDECARS = ROOT / "ai-memory" / "transcripts" / "incoming" / "sidecars"
TZ = ZoneInfo("America/Phoenix")
sys.path.insert(0, str(BASE))
import stall_rule as sr  # noqa: E402

WATCHED = [
    ROOT / "ai-memory" / "Iris_Core_Identity_v1.md",
    ROOT / "ai-memory" / "HOLISM_PRINCIPLE.md",
    ROOT / "ai-memory" / "IDENTITY_CORE.md",
    ROOT / "ai-memory" / "BELIEF_LAYER.md",
    ROOT / "ai-memory" / "BEHAVIORAL_LAYER.md",
    ROOT / "ai-memory" / "Values_Learned_from_Drayden.md",
    ROOT / "deliverables" / "Iris_Core_Identity_v1.md",
    ROOT / "ai-memory" / "hot" / "HOT_START.txt",
    ROOT / "ai-memory" / "hot" / "where_we_are.md",
    ROOT / "ai-memory" / "interruption_pass_ledger.jsonl",
    ROOT / "ai-memory" / "stall_events.jsonl",
    SIDECARS / "call-2026-11-16-09.holds.jsonl",
    SIDECARS / "call-2026-11-16-10.holds.jsonl",
]
SILENCE_DIR = Path("/workspace/silence-threshold")


def snap():
    out = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in WATCHED if p.exists()}
    out["__missing__"] = sorted(str(p) for p in WATCHED if not p.exists())
    for p in sorted(SILENCE_DIR.rglob("*")):
        if p.is_file():
            out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def T(s):
    return datetime.fromisoformat(s).replace(tzinfo=TZ) if "+" not in s and s.count("-") < 3 else datetime.fromisoformat(s)


def iso(d):
    return d.isoformat()


class G:
    """Synthetic silence_gate/1 writer (same field names as the real gate)."""

    def __init__(self, t0):
        self.ev, self.t0, self.seq = [], t0, 0
        self.add("gate_start", t0, tracks=["You", "Bot"], config={"hold_flag_s": 10.0, "echo_window_s": 1.0})

    def add(self, event, t, **kw):
        self.seq += 1
        rec = {"event": event, "t": iso(t), **kw, "schema": "silence_gate/1", "seq": self.seq}
        self.ev.append(rec)
        return rec

    def mstart(self, t, awaiting, last_caller, last_remote):
        return self.add("mutual_silence_start", t, flagged_at=iso(t + timedelta(seconds=10)),
                        flagged_after_s=10.0, threshold_s=10.0, awaiting=awaiting,
                        last_caller_speech=iso(last_caller) if last_caller else None,
                        last_remote_speech=iso(last_remote) if last_remote else None)

    def progress(self, start, t, awaiting):
        return self.add("mutual_silence_progress", t, start=iso(start), awaiting=awaiting,
                        held_s=(t - start).total_seconds())

    def mend(self, start, t, awaiting, by, reason="speech_resumed"):
        return self.add("mutual_silence_end", t, start=iso(start), held_s=(t - start).total_seconds(),
                        awaiting=awaiting, resumed_by=by, reason=reason)

    def bot_resume(self, start, t):
        return self.add("hold_end", t, track="Bot", hold_start=iso(start),
                        held_s=(t - start).total_seconds(), reason="speech_resumed")

    def stop(self, t):
        return self.add("gate_stop", t, summary={})

    def write(self, path):
        path.write_text("".join(json.dumps(e) + "\n" for e in self.ev), encoding="utf-8")


def turns_file(path, rows):
    path.write_text("".join(json.dumps({"index": i + 1, "speaker": sp, "start": iso(st), "duration_s": d,
                                        "text": tx}) + "\n" for i, (sp, st, d, tx) in enumerate(rows)),
                    encoding="utf-8")


class Base(unittest.TestCase):
    def setUp(self):
        self.before = snap()
        self.tmp = Path(tempfile.mkdtemp(prefix="stall_rule_test_"))
        self.ledger = self.tmp / "stall_events.jsonl"
        os.environ["STALL_LEDGER"] = str(self.ledger)
        os.environ["INTERRUPTION_PASS_LEDGER"] = str(self.tmp / "ip_ledger.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.environ.pop("STALL_LEDGER", None)
        os.environ.pop("INTERRUPTION_PASS_LEDGER", None)
        self.assertEqual(snap(), self.before, "a protected file changed")

    def copy_call(self, stem):
        for suf in (".holds.jsonl", ".turns.jsonl"):
            shutil.copy(SIDECARS / (stem + suf), self.tmp / (stem + suf))
        return self.tmp / (stem + ".holds.jsonl")


class TestTonightReplay(Base):
    def test_call_09_replay_9_55_46_is_not_a_stall(self):
        h = self.copy_call("call-2026-11-16-09")
        det = sr.scan(h, write=True)
        bot = det.candidates
        self.assertEqual(len(bot), 1)
        self.assertEqual(bot[0]["start_label"], "2026-11-16 9:55:46 PM MST")
        self.assertIn("ended_by_iris (echo-adjusted", bot[0]["verdict"])
        self.assertEqual(det.fires, [])
        self.assertEqual(det.skipped.get("caller_silence"), 2)
        self.assertFalse(self.ledger.exists())

    def test_call_10_replay_false_candidate_a_true_stall_b(self):
        h = self.copy_call("call-2026-11-16-10")
        det = sr.scan(h, write=True)
        by_start = {c["start_label"]: c for c in det.candidates}
        a = by_start["2026-11-16 10:18:30 PM MST"]   # 221.6 s after "Thank you."
        b = by_start["2026-11-16 10:22:27 PM MST"]   # 61.5 s after "Iris are you there?"
        self.assertEqual(a["expectation"], "low")
        self.assertNotEqual(a["verdict"], "fired")
        self.assertEqual(b["expectation"], "high")
        self.assertEqual(b["verdict"], "fired")
        self.assertEqual(len(det.fires), 1)
        f = det.fires[0]
        self.assertEqual(f["detected_label"], "2026-11-16 10:22:47 PM MST")
        self.assertEqual(f["caller_last_turn"], "Iris are you there?")
        self.assertEqual(f["gate_classification"], "model_stall_candidate")
        self.assertEqual(len(det.closes), 1)
        self.assertTrue(det.closes[0]["ended_by"].startswith("Iris"))
        self.assertAlmostEqual(det.closes[0]["duration_s"], 61.506, places=2)
        rows = sr.load_ledger(self.ledger)
        self.assertEqual([r["kind"] for r in rows], ["stall_detected", "stall_closed"])
        self.assertEqual(rows[1]["stall_id"], rows[0]["id"])
        # (c) and (d): the two ~13 s silences never fire
        for k in ("2026-11-16 10:17:31 PM MST", "2026-11-16 10:22:12 PM MST"):
            self.assertNotEqual(by_start[k]["verdict"], "fired")

    def test_call_10_a_alone_does_not_fire(self):
        h = self.copy_call("call-2026-11-16-10")
        evs = [e for e in sr.read_holds(h) if e.get("seq", 0) < 1000]
        cut = [e for e in evs if sr._dt(e["t"]) < T("2026-11-16T22:22:10-07:00")]
        det = sr.scan(h, events=cut)
        self.assertEqual(det.fires, [])

    def test_without_turns_file_real_call_uses_unknown_threshold(self):
        h = self.copy_call("call-2026-11-16-10")
        (self.tmp / "call-2026-11-16-10.turns.jsonl").unlink()
        det = sr.scan(h)
        # without text, (a) is "unknown" (30 s) and fires; documented limit
        self.assertEqual(len(det.fires), 1)
        self.assertEqual(det.fires[0]["expectation"], "unknown")
        self.assertEqual(det.fires[0]["start_label"], "2026-11-16 10:18:30 PM MST")


class TestSynthetic(Base):
    def stall_3_5_min(self):
        """Modeled on call 974d9cc9: Iris's last speech 11:55:17, caller
        question 11:56:32, caller calls into the quiet, Iris back at 11:58:48."""
        d = "2026-11-16T"
        g = G(T(d + "11:51:34-07:00"))
        last_bot = T(d + "11:55:17-07:00")
        q_end = T(d + "11:56:35-07:00")
        g.add("hold_start", last_bot, track="Bot", flagged_at=iso(last_bot + timedelta(seconds=10)), awaiting="caller")
        s1 = q_end
        g.mstart(s1, "bot", q_end, last_bot)
        g.progress(s1, s1 + timedelta(seconds=40), "bot")
        e1 = T(d + "11:57:20-07:00")
        g.mend(s1, e1, "bot", "You")
        s2 = T(d + "11:57:22-07:00")
        g.mstart(s2, "bot", s2, last_bot)
        g.progress(s2, s2 + timedelta(seconds=40), "bot")
        g.progress(s2, s2 + timedelta(seconds=70), "bot")
        back = T(d + "11:58:48-07:00")
        g.mend(s2, back, "bot", "Bot")
        g.bot_resume(last_bot, back)
        g.stop(T(d + "12:31:52-07:00"))
        h = self.tmp / "call-syn-0974.holds.jsonl"
        g.write(h)
        turns_file(self.tmp / "call-syn-0974.turns.jsonl", [
            ("Bot", last_bot - timedelta(seconds=2.28), 2.28, "Yes, living notes."),
            ("You", T(d + "11:56:32-07:00"), 3.0, "Can you reframe that file, I can't find it"),
            ("You", T(d + "11:57:20-07:00"), 1.5, "Are you there?"),
            ("Bot", back, 2.0, "Not broken."),
        ])
        return h

    def test_3_5_minute_model_side_stall_fires_once(self):
        det = sr.scan(self.stall_3_5_min(), write=True)
        self.assertEqual(len(det.fires), 1)
        f = det.fires[0]
        self.assertEqual(f["expectation"], "high")
        self.assertEqual(f["duration_at_detection_s"], 20.0)
        self.assertEqual(f["detected_label"], "2026-11-16 11:56:55 AM MST")
        self.assertEqual(f["cause"], "unknown")
        self.assertEqual(f["status"], "pending")
        self.assertFalse(f["delivered_aloud"])
        c = det.closes[0]
        self.assertAlmostEqual(c["model_silence_s"], 211.0, places=1)   # 11:55:17 -> 11:58:48
        self.assertTrue(c["ended_by"].startswith("Iris"))
        self.assertEqual(det.skipped.get("debounced_same_episode"), 1)

    def test_caller_silence_never_fires(self):
        g = G(T("2026-11-16T20:00:00-07:00"))
        s = T("2026-11-16T20:01:00-07:00")
        g.add("mutual_silence_start", s, flagged_at=iso(s + timedelta(seconds=10)), awaiting="caller",
              last_caller_speech=iso(s - timedelta(seconds=5)), last_remote_speech=iso(s))
        for k in range(1, 11):
            g.progress(s, s + timedelta(seconds=30 * k + 10), "caller")
        g.mend(s, s + timedelta(seconds=400), "caller", "You")
        g.stop(s + timedelta(seconds=500))
        h = self.tmp / "c.holds.jsonl"
        g.write(h)
        det = sr.scan(h)
        self.assertEqual(det.fires, [])
        self.assertEqual(det.skipped.get("caller_silence"), 1)

    def test_echo_guard_on_start(self):
        g = G(T("2026-11-16T20:00:00-07:00"))
        s = T("2026-11-16T20:01:00-07:00")
        # gate said "bot", but the caller's "speech" ended only 0.4 s after Iris's: mic echo
        g.mstart(s, "bot", s, s - timedelta(seconds=0.4))
        g.progress(s, s + timedelta(seconds=40), "bot")
        g.mend(s, s + timedelta(seconds=60), "bot", "You")
        g.stop(s + timedelta(seconds=70))
        h = self.tmp / "e.holds.jsonl"
        g.write(h)
        det = sr.scan(h)
        self.assertEqual(det.fires, [])
        self.assertEqual(det.skipped.get("echo_guard"), 1)

    def test_echo_turns_are_not_the_callers_last_turn(self):
        s = T("2026-11-16T20:00:10-07:00")
        turns = sr.read_turns(None)
        rows = [{"speaker": "You", "start": s - timedelta(seconds=9), "end": s - timedelta(seconds=7),
                 "text": "Thank you.", "index": 1},
                {"speaker": "Bot", "start": s - timedelta(seconds=3), "end": s - timedelta(seconds=0.5),
                 "text": "What's on your mind?", "index": 2},
                {"speaker": "You", "start": s - timedelta(seconds=3), "end": s - timedelta(seconds=0.4),
                 "text": "What's on your mind?", "index": 3}]
        utt = sr.caller_last_utterance(rows, s, dict(sr.DEFAULTS))
        self.assertEqual(utt["text"], "Thank you.")
        self.assertEqual(turns, [])

    def test_echo_adjusted_end_counts_as_iris(self):
        g = G(T("2026-11-16T20:00:00-07:00"))
        s = T("2026-11-16T20:01:00-07:00")
        g.mstart(s, "bot", s, s - timedelta(seconds=8))
        e = s + timedelta(seconds=14)
        g.mend(s, e, "bot", "You")
        g.bot_resume(s - timedelta(seconds=8), e + timedelta(seconds=0.02))
        g.stop(e + timedelta(seconds=20))
        h = self.tmp / "ea.holds.jsonl"
        g.write(h)
        det = sr.scan(h)
        self.assertEqual(det.fires, [])
        self.assertIn("echo-adjusted", det.candidates[0]["verdict"])

    def test_one_fire_per_episode_and_rearm_on_iris_speech(self):
        g = G(T("2026-11-16T20:00:00-07:00"))
        lb = T("2026-11-16T20:00:50-07:00")
        s = T("2026-11-16T20:01:00-07:00")
        for k in range(3):   # caller keeps calling into the quiet, Iris never answers
            st = s + timedelta(seconds=100 * k)
            g.mstart(st, "bot", st, lb)
            g.progress(st, st + timedelta(seconds=40), "bot")
            g.mend(st, st + timedelta(seconds=90), "bot", "You")
        back = s + timedelta(seconds=300)
        g.bot_resume(lb, back)
        st2 = back + timedelta(seconds=30)
        g.mstart(st2, "bot", st2, back + timedelta(seconds=20))   # new episode after Iris spoke
        g.progress(st2, st2 + timedelta(seconds=40), "bot")
        g.stop(st2 + timedelta(seconds=60))
        h = self.tmp / "ep.holds.jsonl"
        g.write(h)
        det = sr.scan(h, write=True)
        self.assertEqual(len(det.fires), 2)
        self.assertEqual(det.skipped.get("debounced_same_episode"), 2)
        self.assertEqual(det.closes[0]["ended_by"], "Iris (speech resumed)")
        self.assertEqual(det.closes[1]["ended_by"], "call ended (capture stopped)")
        # writing the same replay again adds nothing
        n = len(sr.load_ledger(self.ledger))
        sr.scan(h, write=True)
        self.assertEqual(len(sr.load_ledger(self.ledger)), n)
        ids = [r["id"] for r in sr.load_ledger(self.ledger) if r["kind"] == "stall_detected"]
        self.assertEqual(ids, ["ST-20261116-001", "ST-20261116-002"])


class TestEndOfCall(Base):
    def _one(self, tail):
        g = G(T("2026-11-16T20:00:00-07:00"))
        s = T("2026-11-16T20:01:00-07:00")
        g.mstart(s, "bot", s, s - timedelta(seconds=5))
        tail(g, s)
        h = self.tmp / "end.holds.jsonl"
        g.write(h)
        return sr.scan(h)

    def test_gate_stop_before_deadline(self):
        det = self._one(lambda g, s: g.stop(s + timedelta(seconds=15)))
        self.assertEqual(det.fires, [])

    def test_capture_stopped_before_deadline(self):
        det = self._one(lambda g, s: (g.mend(s, s + timedelta(seconds=12), "bot", None, "capture_stopped"),
                                      g.stop(s + timedelta(seconds=12))))
        self.assertEqual(det.fires, [])

    def test_open_silence_at_end_of_file_not_fired(self):
        det = self._one(lambda g, s: None)
        self.assertEqual(det.fires, [])
        self.assertEqual(det.candidates[0]["verdict"], "no_later_event")

    def test_events_after_call_end_ignored(self):
        def tail(g, s):
            g.stop(s + timedelta(seconds=15))
            g.mstart(s + timedelta(seconds=20), "bot", s + timedelta(seconds=20), s)
            g.progress(s + timedelta(seconds=20), s + timedelta(seconds=80), "bot")
        det = self._one(tail)
        self.assertEqual(det.fires, [])
        self.assertGreaterEqual(det.skipped.get("after_call_end", 0), 2)

    def test_live_watch_fires_and_writes_outputs(self):
        g = G(T("2026-11-16T20:00:00-07:00"))
        s = T("2026-11-16T20:01:00-07:00")
        g.mstart(s, "bot", s, s - timedelta(seconds=5))
        h = self.tmp / "live.holds.jsonl"
        g.write(h)
        turns_file(self.tmp / "live.turns.jsonl", [("You", s - timedelta(seconds=2), 2.0, "Can you check that?")])
        times = [s + timedelta(seconds=x) for x in (12, 15, 21, 25, 30)]

        def clock():   # advances one step per call, then holds
            return times.pop(0) if len(times) > 1 else times[0]
        notes = []
        det = sr.watch(h, ledger=self.ledger, event_file=self.tmp / "live.stalls.jsonl",
                       status_log=self.tmp / "stall_status.log", poll_s=0, clock=clock,
                       max_loops=5, notify=notes.append)
        self.assertEqual(len(det.fires), 1)
        self.assertEqual(det.fires[0]["mode"], "live")
        self.assertEqual(det.fires[0]["detected_label"], "2026-11-16 8:01:21 PM MST")
        self.assertIn(sr.STATUS_LINE, (self.tmp / "stall_status.log").read_text())
        self.assertEqual(len((self.tmp / "live.stalls.jsonl").read_text().splitlines()), 1)
        self.assertEqual(notes, [sr.STATUS_LINE])

    def test_live_idle_stream_does_not_fire(self):
        g = G(T("2026-11-16T20:00:00-07:00"))
        s = T("2026-11-16T20:01:00-07:00")
        g.mstart(s, "bot", s, s - timedelta(seconds=5))
        h = self.tmp / "idle.holds.jsonl"
        g.write(h)
        det = sr.watch(h, ledger=self.ledger, poll_s=0, clock=lambda: s + timedelta(seconds=120), max_loops=2)
        self.assertEqual(det.fires, [])
        self.assertEqual(det.skipped.get("idle_stream_no_fire"), 1)
        self.assertFalse(self.ledger.exists())

    def test_live_after_gate_stop_does_not_fire(self):
        g = G(T("2026-11-16T20:00:00-07:00"))
        s = T("2026-11-16T20:01:00-07:00")
        g.mstart(s, "bot", s, s - timedelta(seconds=5))
        g.stop(s + timedelta(seconds=14))
        h = self.tmp / "ls.holds.jsonl"
        g.write(h)
        det = sr.watch(h, ledger=self.ledger, poll_s=0, clock=lambda: s + timedelta(seconds=25), max_loops=3)
        self.assertEqual(det.fires, [])
        self.assertTrue(det.ended)


class TestMalformedAndPieces(Base):
    def test_malformed_lines_counted_and_valid_stall_still_found(self):
        g = G(T("2026-11-16T20:00:00-07:00"))
        s = T("2026-11-16T20:01:00-07:00")
        g.mstart(s, "bot", s, s - timedelta(seconds=5))
        g.progress(s, s + timedelta(seconds=40), "bot")
        g.stop(s + timedelta(seconds=50))
        h = self.tmp / "m.holds.jsonl"
        lines = [json.dumps(e) for e in g.ev]
        junk = ["{not json", "[1, 2, 3]", '"text"', json.dumps({"event": "mutual_silence_start"}),
                json.dumps({"event": "mutual_silence_start", "t": "yesterday", "awaiting": "bot"}),
                json.dumps({"no_event": True}), ""]
        h.write_text("\n".join(lines[:1] + junk + lines[1:]) + "\n{\"event\": \"hold_st", encoding="utf-8")
        det = sr.scan(h)
        self.assertEqual(det.malformed, 7)
        self.assertEqual(len(det.fires), 1)
        self.assertEqual(det.fires[0]["expectation"], "unknown")
        self.assertEqual(det.fires[0]["duration_at_detection_s"], 30.0)

    def test_tail_holds_half_written_line(self):
        p = self.tmp / "t.jsonl"
        p.write_text('{"event": "a", "t": "x"}\n{"event": "b"', encoding="utf-8")
        tl = sr.Tail(p)
        self.assertEqual(len(tl.read()), 1)
        with open(p, "a") as f:
            f.write(', "t": "y"}\n')
        self.assertEqual(tl.read(), [{"event": "b", "t": "y"}])

    def test_missing_file_and_bad_turns(self):
        det = sr.scan(self.tmp / "nope.holds.jsonl")
        self.assertEqual(det.fires, [])
        bad = self.tmp / "b.turns.jsonl"
        bad.write_text('garbage\n{"speaker": "You", "start": "bad", "duration_s": 1}\n[]\n', encoding="utf-8")
        self.assertEqual(sr.read_turns(bad), [])

    def test_expectation_classes(self):
        for t in ("Thank you.", "Okay.", "Cool.", "Alright, cool.", "Mm.", "See you then.",
                  "Sorry, I'm gonna take this call I'll be right back.", "Okay, you stop talking."):
            self.assertEqual(sr.expectation(t), "low", t)
        for t in ("Iris are you there?", "Are you there", "Can you check that file",
                  "Alright, you wanna look into that and see what you come up with?", "Iris"):
            self.assertEqual(sr.expectation(t), "high", t)
        for t in ("I see there.", "do that then I'll leave them.", "the gate left the core capture alone."):
            self.assertEqual(sr.expectation(t), "neutral", t)
        self.assertEqual(sr.expectation(""), "unknown")
        self.assertEqual(sr.utterance_expectation(
            {"text": "maybe that would be my cue. Thank you.", "last_fragment": "Thank you."}), "low")

    def test_fallback_text_is_plain_and_never_guesses(self):
        self.assertIn("isn't known", sr.STATUS_LINE)
        low = sr.STATUS_LINE.lower()
        for b in sr.BANNED_FALLBACK:
            self.assertNotIn(b, low)
        st = sr.compose_statement(20)
        self.assertIn("Cause: unknown", st)
        with self.assertRaises(ValueError):
            sr.check_no_loop("Hang tight, I'm still here")

    def test_candidates_read_interruption_ledger_read_only(self):
        h = self.copy_call("call-2026-11-16-10")
        sr.scan(h, write=True)
        ip = Path(os.environ["INTERRUPTION_PASS_LEDGER"])
        ip.write_text(json.dumps({"id": "IP-X", "kind": "attempt", "status": "miss", "notes": "other"}) + "\n")
        before = ip.read_bytes()
        c = sr.candidates()
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["status"], "pending")
        self.assertIn("interruption_pass.py record", c[0]["suggested_command"])
        self.assertNotIn(" miss ", c[0]["suggested_command"])
        self.assertEqual(ip.read_bytes(), before)
        ip.write_text(json.dumps({"id": "IP-Y", "kind": "attempt", "status": "pending",
                                  "notes": f"from stall ledger {c[0]['stall_id']}"}) + "\n")
        self.assertEqual(sr.candidates(), [])

    def test_cli_scan_and_template(self):
        h = self.copy_call("call-2026-11-16-10")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, str(SCRIPT), "scan", str(h)], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("fires: 1", r.stdout)
        r = subprocess.run([sys.executable, str(SCRIPT), "template"], capture_output=True, text=True, env=env)
        self.assertIn(sr.STATUS_LINE, r.stdout)
        self.assertFalse(self.ledger.exists())


if __name__ == "__main__":
    unittest.main()
