"""Epicenter buffer, phase 1 (Drayden's go: voice call efafef42, 2026-11-19 ~1:40 PM MST).
Design: ai-memory/design/Epicenter_Buffer_Design_2026-11-19.md. Hermetic: temp folders only;
the real relay files are opened read-only."""
import contextlib, io, json, os, re, sys, tempfile, unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import importlib.util as _ilu  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
OT = PROJECT_ROOT
sys.path.insert(0, str(OT)); sys.path.insert(0, str(OT / "core"))  # Stage 7: trunk scripts live in core/
import epicenter as ep  # noqa: E402
import post_interaction_capture as pic  # noqa: E402

REAL_RELAY = OT / "ai-memory/transcripts/relay/437dc851.relay.txt"


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.d = d
        (d / "relay").mkdir()
        (d / "cmap.json").write_text(json.dumps({"entries": [
            {"id": "cm29", "topic": "epicenter buffer design", "alts": ["recent turns buffer"]}]}))
        (d / "closed.json").write_text(json.dumps({"call_id": "aaaaaaaa"}))
        self.env = mock.patch.dict(os.environ, {
            "EPICENTER_PATH": str(d / "hot/epicenter.md"),
            "EPICENTER_LEDGER": str(d / "warm/epicenter_ledger.jsonl"),
            "EPICENTER_CLOSED": str(d / "closed.json"),
            "EPICENTER_RELAY_DIR": str(d / "relay"),
            "EPICENTER_CONTEXT_MAP": str(d / "cmap.json"),
        })
        self.env.start()
        self.buf = d / "hot/epicenter.md"
        self.ledger = d / "warm/epicenter_ledger.jsonl"

    def tearDown(self):
        self.env.stop()
        self.td.cleanup()

    def run_ep(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = ep.main(list(argv))
        return rc, out.getvalue()

    def entries(self):
        return ep.parse_buffer(self.buf.read_text())["entries"]

    def turn(self, text, call="cccccccc", **kw):
        argv = ["turn", "--call", call, "--in", text, "--quiet"]
        for k, v in kw.items():
            argv += [f"--{k.replace('_', '-')}", v]
        return self.run_ep(*argv)


class TestSizeAndEviction(Base):
    def test_six_entries_max_and_ledger_has_pointers_only(self):
        # 2026-11-28 load-in redesign: 20 entries (10 exchanges), was 6
        for i in range(12):
            self.turn(f"question number {i} about the pipe", prev_reply=f"answer number {i} on the pipe")
        es = self.entries()
        self.assertEqual(len(es), ep.MAX_ENTRIES)
        rows = [json.loads(l) for l in self.ledger.read_text().splitlines()]
        self.assertEqual(len(rows), 24 - ep.MAX_ENTRIES)  # 12 replies + 12 questions
        for r in rows:
            self.assertNotIn("text", r)
            self.assertEqual(r["reason"], "evicted")
            self.assertIn("anchor", r)
            for v in r.values():
                self.assertNotIn("question number", json.dumps(v))
        self.assertTrue(es[-1]["text"].startswith("question number 11"))

    def test_byte_cap_trims_oldest_to_pointer_first_newest_intact(self):
        long = lambda tag: (tag + " ") * 60  # ~540 chars each (2026-11-28: 6 exchanges to pass the 4,800 B cap)
        self.turn(long("drayden0"))
        for i in range(1, 6):
            self.turn(long(f"drayden{i}"), prev_reply=long(f"iris{i}"))
        self.run_ep("focus", "--call", "cccccccc", "--quiet", "--topic", "t" * 80, "--open", "o" * 120,
                    "--waiting", "w" * 120, "--owed", "x" * 80)
        self.run_ep("reply", "--call", "cccccccc", "--text", long("iris9"), "--quiet")
        size = len(self.buf.read_bytes())
        self.assertLessEqual(size, ep.MAX_BYTES)
        es = self.entries()
        self.assertEqual(es[0]["text"], ep.SEE)
        self.assertNotEqual(es[-1]["text"], ep.SEE)
        self.assertLessEqual(len(es[-1]["text"]), ep.ENTRY_CHARS)
        self.assertNotEqual(es[-2]["text"], ep.SEE)
        # header byte count is the true size
        self.assertIn(f"{size:,} B", self.buf.read_text().splitlines()[0])

    def test_new_call_moves_old_entries_to_ledger(self):
        self.turn("first call words", call="11111111")
        self.turn("second call words", call="22222222")
        b = ep.parse_buffer(self.buf.read_text())
        self.assertEqual(b["call"], "22222222")
        self.assertEqual(len(b["entries"]), 1)
        rows = [json.loads(l) for l in self.ledger.read_text().splitlines()]
        self.assertEqual(rows[-1]["reason"], "new-call")


class TestMergeAndTrim(Base):
    def test_relay_fragments_merge_across_tool_rows(self):
        rel = self.d / "relay/dddddddd.relay.txt"
        rel.write_text("# Relay text, call dddddddd\n"
                       "2026-11-19 1:00:01 PM MST  Drayden: So I was\n"
                       "2026-11-19 1:00:03 PM MST  Drayden: thinking about the\n"
                       "2026-11-19 1:00:05 PM MST  Drayden: buffer.\n"
                       "2026-11-19 1:00:08 PM MST  Iris: Okay.\n"
                       "2026-11-19 1:00:08 PM MST  tool: [search]\n"
                       "2026-11-19 1:00:10 PM MST  Iris: Found it.\n"
                       "2026-11-19 1:00:12 PM MST  call (relayed request) [t1u]: harness text\n")
        self.run_ep("turn", "--relay", str(rel), "--quiet")
        es = self.entries()
        self.assertEqual([e["speaker"] for e in es], ["Drayden", "Iris"])
        self.assertEqual(es[0]["text"], "So I was thinking about the buffer.")
        self.assertEqual(es[0]["tag"], "relay L2-4")
        self.assertEqual(es[1]["text"], "Okay. Found it.")
        self.assertEqual(es[1]["state"], "spoken")

    def test_relay_incremental_continues_open_turn(self):
        rel = self.d / "relay/eeeeeeee.relay.txt"
        rel.write_text("2026-11-19 1:00:01 PM MST  Drayden: part one\n")
        self.run_ep("turn", "--relay", str(rel), "--call", "eeeeeeee", "--quiet")
        with open(rel, "a") as f:
            f.write("2026-11-19 1:00:03 PM MST  Drayden: part two\n2026-11-19 1:00:06 PM MST  Iris: Got it.\n")
        self.run_ep("turn", "--relay", str(rel), "--call", "eeeeeeee", "--quiet")
        es = self.entries()
        self.assertEqual(len(es), 2)
        self.assertEqual(es[0]["text"], "part one part two")
        self.assertEqual(es[0]["id"], "Eeeeeeeee-01")
        self.assertFalse(self.ledger.exists())

    def test_inbound_consecutive_same_speaker_merges(self):
        self.turn("wait")
        self.turn("go on with the size question")
        es = self.entries()
        self.assertEqual(len(es), 1)
        self.assertEqual(es[0]["text"], "wait go on with the size question")

    def test_uses_parse_turns_unchanged(self):
        with mock.patch.object(pic, "parse_turns", wraps=pic.parse_turns) as m:
            ep.merge_turns([{"speaker": "Drayden", "stamp": "2026-11-19 1:00:00 PM MST", "text": "hi",
                             "lines": [1], "src": ["x"]}])
            self.assertTrue(m.called)

    def test_truncation_drayden_first60_last200(self):
        # 2026-11-28 load-in redesign: first 120 + [cut] + last 370 above 500 chars (was 60/200 above 280)
        t = "A" * 200 + "M" * 100 + "Z" * 400
        out = ep.trim(t, "Drayden")
        self.assertEqual(out, "A" * 120 + " [cut] " + "Z" * 370)
        self.assertLessEqual(len(out), ep.ENTRY_CHARS)
        self.assertEqual(ep.trim("short", "Drayden"), "short")
        x = "y" * 280
        self.assertEqual(ep.trim(x, "Drayden"), x)

    def test_truncation_iris_first_and_last_sentence(self):
        t = "First thing. " + "Middle sentence goes on. " * 20 + "Last thing."
        self.assertEqual(ep.trim(t, "Iris"), "First thing. [cut] Last thing.")
        big = "F" * 200 + ". " + "m. " * 50 + "L" * 250 + "."
        out = ep.trim(big, "Iris")
        self.assertLessEqual(len(out), ep.ENTRY_CHARS)
        self.assertIn("[cut]", out)


class TestRedaction(Base):
    def test_patterns(self):
        s = ("mail me at drayden.test@example.com, ssn 123-45-6789, account number is 4400 1234 5678, "
             "card 4111111111111111, my password is hunter2 and the PIN: 4321 on 2026-11-19 at 1:05:00 PM")
        r = ep.redact(s)
        for bad in ("drayden.test@example.com", "123-45-6789", "4400 1234 5678", "4111111111111111", "hunter2", "4321"):
            self.assertNotIn(bad, r)
        self.assertIn("2026-11-19", r)
        self.assertIn("1:05:00", r)

    def test_redacted_in_buffer_and_focus(self):
        self.turn("send it to someone@example.org with password: opensesame")
        txt = self.buf.read_text()
        self.assertNotIn("someone@example.org", txt)
        self.assertNotIn("opensesame", txt)
        self.run_ep("focus", "--call", "cccccccc", "--quiet", "--focus", "mail | to a@example.net | x | y")
        self.assertNotIn("a@example.net", self.buf.read_text())


class TestFreshness(Base):
    def test_fresh_then_stale_by_age(self):
        self.turn("hello there")
        rc, out = self.run_ep("read", "--call", "cccccccc")
        self.assertEqual(rc, 0)
        self.assertIn("FRESH", out)
        old = ep.label(ep.now() - timedelta(minutes=11))
        txt = re.sub(r"updated [^|]+\|", f"updated {old} |", self.buf.read_text(), count=1)
        self.buf.write_text(txt)
        rc, out = self.run_ep("read", "--call", "cccccccc")
        self.assertEqual(rc, 1)
        self.assertIn("STALE", out)
        self.assertNotIn("hello there", out)  # skipped, not printed

    def test_closed_call_skipped(self):
        self.turn("hi", call="aaaaaaaa")  # aaaaaaaa is in last_call_closed
        rc, out = self.run_ep("read")
        self.assertEqual(rc, 1)
        self.assertIn("already ended", out)

    def test_relay_ended_header_skipped(self):
        (self.d / "relay/bbbbbbbb.relay.txt").write_text("# Relay text, call bbbbbbbb\n# Ended 2026-11-19 1:00:00 PM MST\n")
        self.turn("hi", call="bbbbbbbb")
        self.assertEqual(self.run_ep("read")[0], 1)

    def test_call_mismatch_and_closed_state(self):
        self.turn("hi")
        self.assertEqual(self.run_ep("read", "--call", "99999999")[0], 1)
        self.run_ep("close", "--quiet")
        rc, out = self.run_ep("read", "--call", "cccccccc")
        self.assertEqual(rc, 1)
        self.assertIn("state closed", out)

    def test_empty_init_is_stale(self):
        self.run_ep("init", "--quiet")
        rc, out = self.run_ep("read")
        self.assertEqual(rc, 1)
        self.assertIn("empty buffer", out)


class TestAtomic(Base):
    def test_prev_kept_and_no_temp_left(self):
        self.turn("one")
        first = self.buf.read_text()
        self.turn("two", prev_reply="reply one")
        self.assertEqual((self.buf.parent / "epicenter.md.prev").read_text(), first)
        self.assertEqual([p.name for p in self.buf.parent.glob("*.tmp")], [])

    def test_failed_replace_leaves_buffer_intact(self):
        self.turn("one")
        before = self.buf.read_text()
        with mock.patch("os.replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.turn("two")
        self.assertEqual(self.buf.read_text(), before)
        self.assertIsNotNone(ep.parse_buffer(self.buf.read_text())["entries"])


class TestOtherAndEcho(Base):
    def test_other_placeholder_no_text(self):
        rel = self.d / "relay/ffffffff.relay.txt"
        rel.write_text("2026-11-19 1:00:01 PM MST  Drayden: Guest is here\n"
                       "2026-11-19 1:00:04 PM MST  Guest: hi Iris, my secret plans are these\n"
                       "2026-11-19 1:00:09 PM MST  Iris: Hi.\n")
        self.run_ep("turn", "--relay", str(rel), "--quiet")
        txt = self.buf.read_text()
        self.assertNotIn("secret plans", txt)
        self.assertNotIn("Guest:", txt)
        es = self.entries()
        self.assertEqual(es[1]["speaker"], "Other")
        self.assertIn("Other (not stored) 1:00:04 PM", txt)
        self.assertTrue(es[1]["anchor"].startswith("relay-ffffffff#L2"))
        self.turn("an aside from her", call="ffffffff", speaker="Other")
        self.assertNotIn("an aside", self.buf.read_text())

    def test_relay_echo_within_10s_dropped(self):
        rel = self.d / "relay/12121212.relay.txt"
        rel.write_text("2026-11-19 1:00:01 PM MST  Iris: The pipe is up and the callback fix waits on you.\n"
                       "2026-11-19 1:00:05 PM MST  Drayden: the pipe is up and the callback fix waits on you\n"
                       "2026-11-19 1:00:30 PM MST  Drayden: Okay, what next?\n")
        self.run_ep("turn", "--relay", str(rel), "--quiet")
        es = self.entries()
        self.assertEqual([e["speaker"] for e in es], ["Iris", "Drayden"])
        self.assertEqual(es[1]["text"], "Okay, what next?")

    def test_inbound_echo_dropped_but_not_after_10s(self):
        now = ep.now()
        self.run_ep("reply", "--call", "cccccccc", "--text", "Three exchanges is my pick.", "--state", "spoken",
                    "--at", ep.label(now), "--quiet")
        self.turn("three exchanges is my pick", at=ep.label(now + timedelta(seconds=4)))
        self.assertEqual(len(self.entries()), 1)
        self.turn("three exchanges is my pick", at=ep.label(now + timedelta(seconds=40)))
        self.assertEqual(len(self.entries()), 2)

    def test_pc_log_echo_uses_perception_filter(self):
        log = self.d / "call-2026-11-19-09.txt"
        log.write_text("# Call capture log (Grok Bot)\n"
                       "2026-11-19 9:00:01 AM MST  You: Can you check the build status for me please?\n"
                       "2026-11-19 9:00:05 AM MST  Bot: The build finished and all forty tests passed this morning.\n"
                       "2026-11-19 9:00:07 AM MST  You: Great, then let's move on.\n"
                       "2026-11-19 9:00:09 AM MST  You: The build finished and all forty tests passed this morning.\n")
        with mock.patch.dict(os.environ, {"PERCEPTION_SPLIT_ENABLED": "1"}):
            self.run_ep("turn", "--relay", str(log), "--call", "13131313", "--quiet")
        es = self.entries()
        self.assertEqual([e["speaker"] for e in es], ["Drayden", "Iris", "Drayden"])
        self.assertEqual(es[2]["text"], "Great, then let's move on.")
        self.assertTrue(es[0]["tag"].startswith("pc L"))

    def test_overlap_marked_and_never_merged_across_speakers(self):
        turns = ep.merge_turns([
            {"speaker": "Drayden", "stamp": "2026-11-19 1:00:00 PM MST", "text": "a", "lines": [1], "src": ["1"]},
            {"speaker": "Drayden", "stamp": "2026-11-19 1:00:10 PM MST", "text": "b", "lines": [2], "src": ["2"]},
            {"speaker": "Iris", "stamp": "2026-11-19 1:00:05 PM MST", "text": "c", "lines": [3], "src": ["3"]},
        ])
        self.assertEqual([t["speaker"] for t in turns], ["Drayden", "Iris"])
        self.assertEqual(turns[0]["text"], "a b")
        self.assertTrue(turns[1].get("overlap"))


class TestPendingFocusPointers(Base):
    def test_pending_reply_committed_on_next_turn(self):
        self.turn("q1")
        self.run_ep("reply", "--call", "cccccccc", "--text", "a1", "--quiet")
        self.assertEqual(self.entries()[-1]["state"], "pending")
        self.turn("q2")
        self.assertEqual(self.entries()[1]["state"], "spoken")
        self.turn("q3", prev_reply="a2 was cut off", prev_state="cut")
        self.assertEqual(self.entries()[-2]["state"], "cut")

    def test_focus_limits_refuse_and_persist(self):
        with self.assertRaises(SystemExit):
            self.run_ep("focus", "--call", "cccccccc", "--topic", "t" * 81)
        self.run_ep("focus", "--call", "cccccccc", "--quiet", "--focus", "size | read order | proposal | design file")
        self.turn("next")  # focus persists across turns (only changed on topic change)
        f = ep.parse_buffer(self.buf.read_text())["focus"]
        self.assertEqual(f, {"topic": "size", "open": "read order", "waiting": "proposal", "owed": "design file"})

    def test_depth_pointers_ids_only(self):
        self.turn("let's talk about the epicenter buffer design today")
        self.assertEqual(self.entries()[0]["ptrs"], ["cm29"])
        self.turn("more", ptr="pointers:restate_on_cutoff")
        with self.assertRaises(SystemExit):
            self.turn("bad", ptr="copied text here")

    def test_roundtrip_quotes(self):
        self.turn('he said "read that back" -> now <ok>')
        self.assertEqual(self.entries()[0]["text"], 'he said "read that back" -> now <ok>')


class TestRealRelayDryRun(Base):
    def test_real_relay_read_only_and_capped(self):
        before = REAL_RELAY.read_bytes()
        self.run_ep("turn", "--relay", str(REAL_RELAY), "--quiet")
        self.assertEqual(REAL_RELAY.read_bytes(), before)
        es = self.entries()
        self.assertEqual(len(es), ep.MAX_ENTRIES)   # 2026-11-28: 20 (was 6)
        self.assertLessEqual(len(self.buf.read_bytes()), ep.MAX_BYTES)
        self.assertTrue(all(e["anchor"].startswith("relay-437dc851#L") for e in es))



class TestOpen(Base):
    def test_open_starts_live_buffer_without_a_turn(self):
        rc, out = self.run_ep("open", "--call", "abcdef12")
        self.assertEqual(rc, 0)
        b = ep.parse_buffer(self.buf.read_text())
        self.assertEqual(b["call"], "abcdef12")
        self.assertEqual(b["state"], "live")
        self.assertEqual(b["entries"], [])
        self.assertIn("abcdef12", out)

    def test_open_from_other_closed_call_ledger_points_old_entries(self):
        self.turn("first call words", call="11111111")
        self.run_ep("close", "--call", "11111111", "--quiet")
        self.assertEqual(ep.parse_buffer(self.buf.read_text())["state"], "closed")
        self.run_ep("open", "--call", "22222222", "--quiet")
        b = ep.parse_buffer(self.buf.read_text())
        self.assertEqual(b["call"], "22222222")
        self.assertEqual(b["state"], "live")
        self.assertEqual(b["entries"], [])
        rows = [json.loads(l) for l in self.ledger.read_text().splitlines()]
        self.assertEqual(rows[-1]["reason"], "new-call")
        self.assertNotIn("text", rows[-1])

    def test_open_is_idempotent_when_already_live(self):
        self.run_ep("open", "--call", "abcdef12", "--quiet")
        first = self.buf.read_text()
        mtime = self.buf.stat().st_mtime_ns
        self.run_ep("open", "--call", "abcdef12", "--quiet")
        self.assertEqual(self.buf.read_text(), first)
        self.assertEqual(self.buf.stat().st_mtime_ns, mtime)

    def test_open_reopens_same_call_if_closed(self):
        self.turn("stay in the buffer", call="abcdef12")
        self.run_ep("close", "--call", "abcdef12", "--quiet")
        self.run_ep("open", "--call", "abcdef12", "--quiet")
        b = ep.parse_buffer(self.buf.read_text())
        self.assertEqual(b["call"], "abcdef12")
        self.assertEqual(b["state"], "live")
        self.assertEqual(len(b["entries"]), 1)
        self.assertIn("stay in the buffer", b["entries"][0]["text"])

    def test_open_requires_call(self):
        with self.assertRaises(SystemExit):
            self.run_ep("open")


if __name__ == "__main__":
    unittest.main(verbosity=2)
