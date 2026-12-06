#!/usr/bin/env python3
"""Simulated tests for the audio-pipe watchdog. Does not touch the live receiver or recognizer."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path[:0] = [str(JOB), str(JOB / "pc")]

import pipe_control  # noqa: E402
import pipe_watchdog as w  # noqa: E402

TZ = ZoneInfo("America/Phoenix")
T0 = datetime(2026, 11, 27, 16, 52, 0, tzinfo=TZ).timestamp()


def write(path: Path, obj=None, text=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text is not None else json.dumps(obj, indent=2) + "\n", encoding="utf-8")


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s
        return self.t


class Fixture:
    def __init__(self, root: Path):
        self.root = root
        self.shm = root / "shm"
        self.alerts = root / "alerts"
        self.capture = root / "live-capture"
        self.calls = root / "voice-calls"
        self.state = root / "state"
        self.logs = root / "logs"
        for d in (self.shm, self.alerts, self.capture, self.calls, self.state, self.logs):
            d.mkdir(parents=True, exist_ok=True)
        self.status = self.shm / "status.json"
        self.words = self.shm / "words.jsonl"
        self.beats = self.shm / "beats.json"
        self.cfg = dict(w.DEFAULTS)
        self.cfg.update({
            "enabled": True,
            "control_enabled": True,
            "control_min_interval_seconds": 0,
            "grace_seconds": 60.0,
            "restart_after_seconds": 30.0,
            "packet_stale_seconds": 8.0,
            "status_stale_seconds": 15.0,
            "words_stale_seconds": 20.0,
            "call_fresh_seconds": 180.0,
            "notice_hold_seconds": 30.0,
            "status_path": str(self.status),
            "words_path": str(self.words),
            "beats_path": str(self.beats),
            "alerts_dir": str(self.alerts),
            "state_path": str(self.state / "pipe_watchdog.json"),
            "log_path": str(self.logs / "watchdog.log"),
            "live_capture_dir": str(self.capture),
            "search_index": str(root / "missing-search-index.db"),
            "voice_calls_dirs": [str(self.calls)],
            "closeout_run_dir": str(root / "closeout-run"),
            "token_path": str(root / "no-token.txt"),
            "call_end_debounce_seconds": 30.0,
            "supervisor_recycle_path": str(root / "supervisor_recycled.json"),
        })
        self.sent = []
        self.procs = {"recognizer_alive": True}
        write(self.words, text="")
        write(self.beats, {"beats": []})

    def set_status(self, connected=True, packets=100, clients=1, paused=False, written=None, now=None):
        write(self.status, {
            "connected": connected,
            "paused": paused,
            "packets": packets,
            "fanout": {"clients": clients, "paused": paused, "port": 18795},
            "written": written if written is not None else (now if now is not None else T0),
        })

    def set_live_relay(self, at, entry="t100u"):
        day = self.capture / "day-2026-11-27.jsonl"
        rec = {
            "type": "item",
            "time": w.iso(at),
            "captured_at": w.iso(at),
            "source": "search-index.db messages (in_main_chat=0)",
            "speaker": "voice call -> agent (relayed request)",
            "role": "user",
            "kind": "relay",
            "entry_id": entry,
        }
        with day.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def set_hangup(self, ended_at, call_id="abcd1234"):
        write(self.calls / f"call-{call_id}-0000-0000-0000-000000000000.json", {
            "startedAtMs": int((ended_at - 600) * 1000),
            "endedAtMs": int(ended_at * 1000),
        })

    def tick(self, now, **kw):
        state = w.load_state(self.cfg)
        procs = kw.pop("procs", self.procs)
        result = w.tick(self.cfg, state, now=now, procs=procs, publisher=self.sent.append)
        return result

    def status_doc(self):
        return json.loads((self.alerts / "status.json").read_text(encoding="utf-8"))


class TestControlCrypto(unittest.TestCase):
    def test_seal_roundtrip_and_no_cross_with_af_common(self):
        import af_common
        tok = "c" * 64
        t = T0
        # unseal checks time.time(), so use now
        now = __import__("time").time()
        msg = pipe_control.seal(tok, {"type": "cmd", "cmd": "start", "t": now, "nonce": "n1"})
        obj = pipe_control.unseal(tok, msg)
        self.assertEqual(obj["cmd"], "start")
        self.assertIsNone(pipe_control.unseal("d" * 64, msg))
        self.assertNotEqual(pipe_control.topic(tok), af_common.topic(tok))
        self.assertTrue(pipe_control.topic(tok).startswith("iris-apctl-"))
        # a features-start body must not unseal as a control message
        feat = af_common.seal(tok, {"type": "features-start", "url": "https://example.trycloudflare.com", "t": now})
        self.assertIsNone(pipe_control.unseal(tok, feat))


class TestWatchdog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fx = Fixture(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_call_disconnect_is_expected_not_red(self):
        fx = self.fx
        fx.set_status(connected=False, packets=10, written=T0 - 5, now=T0)
        r = fx.tick(T0 + 70)
        self.assertEqual(r["action"], "expected_disconnect")
        self.assertFalse(r["call"]["live"])
        self.assertFalse(fx.status_doc()["active_red"])
        self.assertFalse(list((fx.alerts / "active").glob("audio_pipe_*.json")))

    def test_live_call_resumes_before_grace_no_red(self):
        fx = self.fx
        fx.set_live_relay(T0 - 10)
        fx.set_status(connected=False, packets=50, written=T0, now=T0)
        r1 = fx.tick(T0 + 1)
        self.assertTrue(r1["call"]["live"])
        self.assertIn(r1["action"], ("call_open_start", "ok", "start_sent"))
        # still down at 20s — no RED yet, start not required until 30
        r2 = fx.tick(T0 + 20)
        self.assertNotEqual(r2["action"], "RED")
        self.assertFalse(fx.status_doc()["active_red"])
        # audio comes back
        fx.set_status(connected=True, packets=80, written=T0 + 25, now=T0 + 25)
        r3 = fx.tick(T0 + 25)
        self.assertIn(r3["action"], ("resolved", "ok", "call_open_audio_ok"))
        self.assertFalse(fx.status_doc()["active_red"])

    def test_live_call_sends_start_at_30s_and_red_at_60s(self):
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=False, packets=20, written=T0, now=T0)
        fx.tick(T0)
        fx.tick(T0 + 29)
        self.assertFalse(fx.status_doc()["active_red"])
        r30 = fx.tick(T0 + 30)
        self.assertTrue(any(p.get("cmd") == "start" for p in fx.sent))
        self.assertIn(r30["action"], ("start_sent", "call_open_start"))
        r60 = fx.tick(T0 + 60)
        self.assertEqual(r60["action"], "RED")
        self.assertTrue(fx.status_doc()["active_red"])
        self.assertEqual(fx.status_doc()["severity"], "RED")
        files = list((fx.alerts / "active").glob("audio_pipe_*.json"))
        self.assertEqual(len(files), 1)
        alert = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertTrue(alert["active"])
        self.assertEqual(alert["severity"], "RED")
        self.assertIn("perception-window break", alert["reason"])
        log = (fx.alerts / "alerts.log").read_text(encoding="utf-8")
        self.assertIn("\"event\": \"RED\"", log)
        notice = (fx.alerts / "call_open.txt").read_text(encoding="utf-8")
        self.assertIn("RED FLAG", notice)
        self.assertEqual(fx.status_doc()["alert_path"], str(files[0]))

    def test_resolve_records_duration_and_moves_file(self):
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=False, packets=20, written=T0, now=T0)
        fx.tick(T0)
        fx.tick(T0 + 60)
        self.assertTrue(fx.status_doc()["active_red"])
        opened = list((fx.alerts / "active").glob("audio_pipe_*.json"))[0]
        fx.set_status(connected=True, packets=40, written=T0 + 90, now=T0 + 90)
        r = fx.tick(T0 + 90)
        self.assertEqual(r["action"], "resolved")
        self.assertFalse(fx.status_doc()["active_red"])
        self.assertFalse(opened.exists())
        resolved = list((fx.alerts / "resolved").glob("audio_pipe_*.json"))
        self.assertEqual(len(resolved), 1)
        rec = json.loads(resolved[0].read_text(encoding="utf-8"))
        self.assertFalse(rec["active"])
        self.assertGreaterEqual(rec["duration_s"], 89)
        self.assertIn("audio resumed", rec["resolved_how"])
        self.assertIn("RESOLVED", (fx.alerts / "call_open.txt").read_text(encoding="utf-8"))
        self.assertIn("RESOLVED", (fx.alerts / "alerts.log").read_text(encoding="utf-8"))

    def test_hangup_during_grace_is_expected(self):
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=False, packets=20, written=T0, now=T0)
        fx.tick(T0 + 1)
        fx.set_hangup(T0 + 20)
        # last relay is older than hangup, so call should not look live
        r = fx.tick(T0 + 40)
        self.assertFalse(r["call"]["live"])
        self.assertEqual(r["action"], "expected_disconnect")
        self.assertFalse(fx.status_doc()["active_red"])
        r2 = fx.tick(T0 + 70)
        self.assertNotEqual(r2["action"], "RED")
        self.assertFalse(fx.status_doc()["active_red"])

    def test_guest_pause_is_not_a_drop(self):
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=True, packets=20, paused=True, written=T0, now=T0)
        r = fx.tick(T0 + 70)
        self.assertEqual(r["pipe"]["kind"], "paused")
        self.assertNotEqual(r["action"], "RED")
        self.assertFalse(fx.status_doc()["active_red"])

    def test_packets_stale_while_live_is_red_after_grace(self):
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=True, packets=50, written=T0, now=T0)
        fx.tick(T0)  # establish last_packet_ts
        # still connected, same packet count, status keeps updating
        for t in (T0 + 10, T0 + 40, T0 + 80):
            fx.set_status(connected=True, packets=50, written=t, now=t)
            r = fx.tick(t)
        self.assertEqual(r["pipe"]["kind"], "packets_stale")
        self.assertEqual(r["action"], "RED")
        self.assertTrue(fx.status_doc()["active_red"])

    def test_recognizer_down_while_live(self):
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.procs = {"recognizer_alive": False}
        fx.set_status(connected=True, packets=80, clients=0, written=T0, now=T0)
        fx.tick(T0)
        # packet count can keep rising (PCM still fanned... actually clients=0, but connected)
        fx.set_status(connected=True, packets=90, clients=0, written=T0 + 61, now=T0 + 61)
        r = fx.tick(T0 + 61)
        self.assertEqual(r["pipe"]["kind"], "recognizer_down")
        self.assertEqual(r["action"], "RED")

    def test_words_stale_is_warning_not_red(self):
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=True, packets=10, written=T0, now=T0)
        fx.tick(T0)
        # words file is old; packets keep flowing; mark speech expected via beats
        os.utime(fx.words, (T0 - 60, T0 - 60))
        write(fx.beats, {"beats": [[T0 + 10, -20.0, True, 120.0]]})
        fx.set_status(connected=True, packets=40, written=T0 + 12, now=T0 + 12)
        r = fx.tick(T0 + 12)
        self.assertIsNotNone(r.get("warning"))
        self.assertIn("words.jsonl stale", r["warning"])
        self.assertNotEqual(r["action"], "RED")
        self.assertFalse(fx.status_doc()["active_red"])

    def test_disabled_toggle_raises_nothing(self):
        fx = self.fx
        fx.cfg["enabled"] = False
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=False, packets=1, written=T0, now=T0)
        r = fx.tick(T0 + 70)
        self.assertEqual(r["action"], "disabled")
        self.assertFalse((fx.alerts / "active").exists() and list((fx.alerts / "active").glob("*.json")))

    def test_call_open_sends_start_when_pipe_is_down(self):
        fx = self.fx
        fx.set_live_relay(T0 - 2)
        fx.set_status(connected=False, packets=0, written=T0 - 1, now=T0)
        r = fx.tick(T0)
        self.assertTrue(r["call"]["live"])
        self.assertTrue(any(p.get("cmd") == "start" for p in fx.sent))
        self.assertEqual(r["action"], "call_open_start")

    def test_mid_outage_backdates_and_can_red_on_first_long_tick(self):
        fx = self.fx
        fx.set_live_relay(T0 + 50)
        # status last written 90s ago, already disconnected
        fx.set_status(connected=False, packets=5, written=T0, now=T0)
        r = fx.tick(T0 + 90)
        self.assertEqual(r["action"], "RED")
        self.assertGreaterEqual(r["silence_s"], 89)

    def test_routine_condition_fields(self):
        fx = self.fx
        fx.set_live_relay(T0)
        fx.set_status(connected=False, packets=1, written=T0, now=T0)
        fx.tick(T0 + 60)
        doc = fx.status_doc()
        self.assertTrue(doc["active_red"])
        self.assertEqual(doc["routine_check"]["condition"], "active_red == true")
        self.assertTrue(Path(doc["routine_check"]["path"]).is_file())

    def test_call_end_is_debounced_and_cancelled_on_return(self):
        """A brief call_live flap must not send call_end (22:42 flap)."""
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=True, packets=80, written=T0, now=T0)
        fx.tick(T0)
        self.assertTrue(w.load_state(fx.cfg).get("was_live"))
        # hang up at T0+10; first not-live tick starts debounce
        fx.set_hangup(T0 + 10)
        r1 = fx.tick(T0 + 12)
        self.assertFalse(r1["call"]["live"])
        self.assertFalse(any(p.get("cmd") == "call_end" for p in fx.sent))
        st = w.load_state(fx.cfg)
        self.assertTrue(st.get("was_live"))
        self.assertIsNotNone(st.get("live_fell_at"))
        # 6 s flap: still no call_end
        r2 = fx.tick(T0 + 18)
        self.assertFalse(any(p.get("cmd") == "call_end" for p in fx.sent))
        # live returns (fresh relay after hangup time — hangup is older than the new relay)
        fx.set_live_relay(T0 + 19, entry="back")
        r3 = fx.tick(T0 + 20)
        self.assertTrue(r3["call"]["live"])
        self.assertIsNone(w.load_state(fx.cfg).get("live_fell_at"))
        self.assertFalse(any(p.get("cmd") == "call_end" for p in fx.sent))

    def test_call_end_sends_after_debounce(self):
        fx = self.fx
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=True, packets=80, written=T0, now=T0)
        fx.tick(T0)
        fx.set_hangup(T0 + 10)
        fx.tick(T0 + 12)
        fx.tick(T0 + 43.0)
        self.assertTrue(any(p.get("cmd") == "call_end" for p in fx.sent))
        self.assertFalse(w.load_state(fx.cfg).get("was_live"))

    def test_send_start_skips_when_supervisor_just_recycled(self):
        fx = self.fx
        rec_path = fx.root / "supervisor_recycled.json"
        fx.cfg["supervisor_recycle_path"] = str(rec_path)
        rec_path.write_text(json.dumps({"at": T0 + 28, "job": "pull_mic", "reason": "connected-but-silent"}))
        fx.set_live_relay(T0 - 5)
        fx.set_status(connected=False, packets=20, written=T0, now=T0)
        fx.tick(T0)
        r = fx.tick(T0 + 30)
        self.assertFalse(any(p.get("cmd") == "start" for p in fx.sent))

class TestCallNoticesAreNotLive(unittest.TestCase):
    """IRI-91 (2026-11-28): system notices, inbound notices and call-end records must not count as a live call."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fx = Fixture(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def _capture(self, at, **kw):
        rec = {"type": "item", "time": w.iso(at), "captured_at": w.iso(at),
               "source": "search-index.db messages (in_main_chat=0)", "speaker": "agent -> voice call (reply on the relay's thread)",
               "role": "assistant", "kind": "reply"}
        rec.update(kw)
        day = self.fx.capture / "day-2026-11-27.jsonl"
        with day.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def _search_index(self, rows):
        import sqlite3
        path = Path(self.tmp.name) / "search-index.db"
        path.unlink(missing_ok=True)
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, agent_id TEXT, entry_id TEXT, role TEXT, "
                    "timestamp_ms INTEGER, body TEXT, seq INTEGER, in_main_chat INTEGER)")
        for i, (eid, role, at, body) in enumerate(rows):
            con.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,0)", (i, "a", eid, role, int(at * 1000), body, i))
        con.commit()
        con.close()
        self.fx.cfg["search_index"] = str(path)

    def test_background_task_notice_in_live_capture_is_not_live(self):
        self._capture(T0 - 10, entry_id="notice-254d9f0f-7e31-4f1f-9a8e-a4f6bf36f6d2", thread="notice-254d9f0f",
                      text="A background task was stopped after 50 minutes so it would not hang.")
        r = w.detect_live_call(self.fx.cfg, T0)
        self.assertFalse(r["live"], r)
        self.assertEqual(r["evidence"], [])

    def test_inbound_notice_is_not_live(self):
        self._capture(T0 - 10, entry_id="inbound-77", kind="inbound", role="user", text="[inbound] new email")
        self._capture(T0 - 8, entry_id="t900s1", kind="reply", text="[inbound] something arrived")
        self.assertFalse(w.detect_live_call(self.fx.cfg, T0)["live"])

    def test_call_end_record_is_not_live_and_ends_a_live_call(self):
        self.fx.set_live_relay(T0 - 60)
        self.assertTrue(w.detect_live_call(self.fx.cfg, T0)["live"])
        self._capture(T0 - 20, entry_id="t2823u", kind="end", role="user", text="call ended")
        r = w.detect_live_call(self.fx.cfg, T0)
        self.assertFalse(r["live"], r)
        self.assertEqual(r["hangup"]["source"], "capture-end")
        # a newer real relay (a new call) is live again
        self.fx.set_live_relay(T0 - 5, entry="t2824u")
        self.assertTrue(w.detect_live_call(self.fx.cfg, T0)["live"])

    def test_real_relay_still_live(self):
        self.fx.set_live_relay(T0 - 10)
        r = w.detect_live_call(self.fx.cfg, T0)
        self.assertTrue(r["live"])
        self.assertEqual(r["evidence"][0]["source"], "live-capture")

    def test_search_index_notice_is_not_live_but_real_message_is(self):
        self._search_index([("notice-aaaa1111-2222", "assistant", T0 - 5, "A background task was stopped after 50 minutes so it would not hang.")])
        self.assertFalse(w.detect_live_call(self.fx.cfg, T0)["live"])
        self._search_index([("notice-aaaa1111-2222", "assistant", T0 - 5, "A background task was stopped after 50 minutes so it would not hang."),
                            ("t2850u", "user", T0 - 30, "What the user said on the call: hello")])
        r = w.detect_live_call(self.fx.cfg, T0)
        self.assertTrue(r["live"])
        self.assertIn("t2850u", r["evidence"][0]["detail"])

    def test_notice_does_not_open_active_mode_in_tick(self):
        fx = self.fx
        self._capture(T0 - 5, entry_id="notice-254d9f0f", text="A background task was stopped after 50 minutes so it would not hang.")
        fx.set_status(connected=False, packets=10, written=T0 - 5, now=T0)
        r = fx.tick(T0 + 70)
        self.assertFalse(r["call"]["live"])
        self.assertFalse(fx.status_doc()["active_red"])


class TestOutageDiagnosis(unittest.TestCase):

    def test_never_claims_pc_offline(self):
        d = w.classify_outage({}, pipe={"reasons": ["receiver reports connected=false"]})
        self.assertNotIn("pc offline", d["text"].lower())
        self.assertNotIn("pc is offline", d["text"].lower())
        # even if a reason tries to say it
        d2 = w.classify_outage({}, pipe={"reasons": ["PC offline"]})
        self.assertNotIn("pc offline", d2["text"].lower())
        self.assertEqual(d2["code"], "unknown")

    def test_tunnel_502_from_receiver_log(self):
        log = (
            "2026-11-27 16:51:39 MST | ConnectionClosedError: keepalive ping timeout\n"
            "2026-11-27 16:53:58 MST | InvalidStatus: server rejected WebSocket connection: HTTP 502\n"
        )
        d = w.classify_outage({}, receiver_log_text=log, sealed_url="https://example.trycloudflare.com")
        self.assertEqual(d["code"], "tunnel_502")
        self.assertIn("tunnel 502", d["text"])

    def test_no_sealed_url(self):
        d = w.classify_outage({}, receiver_log_text="", sealed_url=None)
        self.assertEqual(d["code"], "no_sealed_url")
        self.assertIn("no sealed URL (PC sender not publishing)", d["text"])

    def test_pc_reachable_but_sender_down(self):
        d = w.classify_outage(
            {},
            receiver_log_text="2026-11-27 16:53:58 MST | InvalidStatus: HTTP 502\n",
            sealed_url="https://example.trycloudflare.com",
            helper_status={"running": False, "pids": []},
        )
        self.assertEqual(d["code"], "pc_reachable_sender_down")
        self.assertEqual(d["text"], "PC reachable but sender down")

    def test_red_alert_reason_includes_diagnosis_not_offline(self):
        fx_dir = Path(tempfile.mkdtemp())
        try:
            fx = Fixture(fx_dir)
            fx.cfg["_outage_hooks"] = {
                "receiver_log_text": "2026-11-27 16:53:58 MST | InvalidStatus: HTTP 502\n",
                "sealed_url": "https://example.trycloudflare.com",
            }
            fx.set_live_relay(T0 - 5)
            fx.set_status(connected=False, packets=20, written=T0, now=T0)
            fx.tick(T0)
            r = fx.tick(T0 + 60)
            self.assertEqual(r["action"], "RED")
            alert = json.loads(list((fx.alerts / "active").glob("audio_pipe_*.json"))[0].read_text(encoding="utf-8"))
            self.assertEqual(alert["diagnosis"]["code"], "tunnel_502")
            self.assertIn("Diagnosed case: tunnel 502", alert["reason"])
            self.assertNotIn("PC offline", alert["reason"])
            self.assertNotIn("PC offline", fx.status_doc()["summary"])
            notice = (fx.alerts / "call_open.txt").read_text(encoding="utf-8")
            self.assertIn("Diagnosed case: tunnel 502", notice)
            self.assertIn("not a claim that the PC is offline", notice)
        finally:
            import shutil
            shutil.rmtree(fx_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
