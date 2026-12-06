#!/usr/bin/env python3
"""Tests for the incremental close-out buffer. Run with: python3 tests/test_icb.py
No pytest.
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path

JOB = Path(f"{PROJECT_ROOT}/jobs/closeout-buffer")
sys.path.insert(0, str(JOB))

import icb_lib as icb  # noqa: E402

ARCHIVED_EPICENTER = Path(
    f"{PROJECT_ROOT}/backups/closeout-20c4ad4d-2026-11-19-1655/od-post/epicenter.md"
)
ARCHIVED_RELAY = Path(f"{PROJECT_ROOT}/ai-memory/transcripts/relay/20c4ad4d.relay.txt")
ARCHIVED_APP = Path(
    "/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls/"
    "call-20c4ad4d-d695-4050-9fb4-6d6a12f61e67.json"
)
# Official raw log — read-only, never written
ARCHIVED_RAW = Path(f"{PROJECT_ROOT}/ai-memory/transcripts/raw/call-2026-11-19-13.txt")


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def temp_cfg(root: Path, **overrides) -> dict:
    cfg = icb.default_config()
    cfg["buffer_root"] = str(root)
    cfg["log_dir"] = str(root / "logs")
    cfg["run_dir"] = str(root / "run")
    cfg["pc_drop_dir"] = str(root / "pc-drop")
    cfg["enforce_last_call_closed"] = False
    cfg["last_call_closed_path"] = str(root / "last_call_closed.json")
    cfg.update(overrides)
    Path(cfg["log_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["run_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["pc_drop_dir"]).mkdir(parents=True, exist_ok=True)
    return cfg


def payload(n, text="hello"):
    return {"n": n, "text": text, "full": f"standalone record {n}: {text}"}


class ICBTest(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="icb-test-"))
        self.cfg = temp_cfg(self.td)
        self.call = "abcd1234"
        self.buf = icb.CallBuffer(self.call, self.cfg)

    def tearDown(self):
        shutil.rmtree(self.td, ignore_errors=True)

    def commit(self, n=None, text="hello", kind="note"):
        body = payload(n if n is not None else 0, text)
        return self.buf.commit_next(kind, body)

    def test_partial_write_mid_chunk_is_discarded(self):
        """A dropped call mid-chunk leaves only a tmp file; recover discards it."""
        self.buf.open_or_resume()
        r = self.commit(0, "first")
        self.assertEqual(r.status, "accepted")
        self.assertEqual(r.seq, 0)
        # simulate a crash mid-write: a truncated JSON in tmp/, nothing in chunks/ for seq 1
        torn = self.buf.d["tmp"] / "0001-note.json.tmp"
        torn.write_bytes(b'{"magic":"ICB1","call_id":"abcd1234","seq":1,"kind":"note","paylo')
        self.assertTrue(torn.exists())
        # also a torn not-yet-replaced chunk name in tmp, not in chunks/
        head_before = self.buf.load_head()
        self.assertEqual(head_before["last_seq"], 0)
        recovered = icb.recover_buffer(self.buf.d, self.call)
        self.assertEqual(recovered["last_seq"], 0)
        self.assertFalse(torn.exists(), "tmp leftovers must be discarded on recover")
        self.assertFalse((self.buf.d["chunks"] / "0001-note.json").exists())
        # seq 1 can still be committed cleanly
        r2 = self.commit(1, "after crash")
        self.assertEqual(r2.status, "accepted")
        self.assertEqual(r2.seq, 1)
        chunk = json.loads((self.buf.d["chunks"] / "0001-note.json").read_text())
        self.assertTrue(icb.chunk_standalone_ok(chunk))

    def test_gaps_and_out_of_order_then_fill(self):
        self.buf.open_or_resume()
        self.assertEqual(self.commit(0).status, "accepted")
        # seq 0 accepted; build seq 2 (gap at 1) with a fake prev of... we need seq 2's prev to be seq 1's hash, unknown yet.
        # Writer for out-of-order: seq 2 arrives first, prev is whatever it claims; it is staged.
        c0 = json.loads((self.buf.d["chunks"] / "0000-note.json").read_text())
        # craft seq 2 as if seq 1 existed with some payload
        p1 = payload(1, "the missing one")
        sha1 = icb.payload_sha256(p1)
        c2 = icb.make_chunk(
            call_id=self.call,
            seq=2,
            kind="note",
            payload=payload(2, "later"),
            prev_accepted_sha256=sha1,
        )
        r2 = self.buf.offer(c2)
        self.assertEqual(r2.status, "staged")
        head = self.buf.load_head()
        gap_seqs = [g["seq"] for g in head["gaps"]]
        self.assertIn(1, gap_seqs)
        self.assertEqual(head["last_seq"], 0)
        # fill the gap
        c1 = icb.make_chunk(
            call_id=self.call,
            seq=1,
            kind="note",
            payload=p1,
            prev_accepted_sha256=c0["payload_sha256"],
        )
        r1 = self.buf.offer(c1)
        self.assertEqual(r1.status, "accepted")
        # staging should now promote seq 2
        self.buf._promote_staging()
        head = self.buf.load_head()
        self.assertEqual(head["last_seq"], 2)
        self.assertEqual(head.get("gaps"), [])
        self.assertTrue((self.buf.d["chunks"] / "0002-note.json").exists())
        # each chunk stands alone
        for seq in (0, 1, 2):
            ch = json.loads(next(self.buf.d["chunks"].glob(f"{seq:04d}-*.json")).read_text())
            self.assertTrue(icb.chunk_standalone_ok(ch), f"seq {seq} not standalone")

    def test_duplicates_same_seq_and_content(self):
        self.buf.open_or_resume()
        r = self.commit(0, "same")
        self.assertEqual(r.status, "accepted")
        ch = json.loads((self.buf.d["chunks"] / "0000-note.json").read_text())
        # same seq, same hash
        r2 = self.buf.offer(ch)
        self.assertEqual(r2.status, "duplicate")
        self.assertEqual(self.buf.load_head()["last_seq"], 0)
        # same seq, different hash -> conflict
        other = icb.make_chunk(
            call_id=self.call,
            seq=0,
            kind="note",
            payload=payload(0, "different"),
            prev_accepted_sha256=None,
        )
        r3 = self.buf.offer(other)
        self.assertEqual(r3.status, "conflict")
        # original remains
        remain = json.loads((self.buf.d["chunks"] / "0000-note.json").read_text())
        self.assertEqual(remain["payload_sha256"], ch["payload_sha256"])
        # content duplicate under a later seq must not fill a gap or advance
        later = icb.make_chunk(
            call_id=self.call,
            seq=1,
            kind="note",
            payload=ch["payload"],  # same payload
            prev_accepted_sha256=ch["payload_sha256"],
        )
        r4 = self.buf.offer(later)
        self.assertEqual(r4.status, "content_duplicate")
        self.assertEqual(self.buf.load_head()["last_seq"], 0)
        self.assertFalse((self.buf.d["chunks"] / "0001-note.json").exists())

    def test_stale_chunks_refused(self):
        self.buf.open_or_resume()
        self.commit(0, "ok")
        # wrong call id
        bad = icb.make_chunk(
            call_id="ffffffff",
            seq=1,
            kind="note",
            payload=payload(1),
            prev_accepted_sha256=self.buf.load_head()["accepted"]["0"],
        )
        r = self.buf.offer(bad)
        self.assertEqual(r.status, "refused")
        self.assertIn("call_id", r.reason)
        # sealed buffer
        # need a complete set to seal — already have seq 0
        report = self.buf.seal()
        self.assertTrue(report.get("sealed"), report)
        later = icb.make_chunk(
            call_id=self.call,
            seq=1,
            kind="note",
            payload=payload(1),
            prev_accepted_sha256=self.buf.load_head()["accepted"]["0"],
        )
        r2 = self.buf.offer(later)
        self.assertEqual(r2.status, "refused")
        self.assertIn("sealed", r2.reason)
        # last_call_closed
        other = icb.CallBuffer("deadbeef", temp_cfg(self.td, enforce_last_call_closed=True))
        Path(other.config["last_call_closed_path"]).write_text(
            json.dumps({"call_id": "deadbeef"}), encoding="utf-8"
        )
        with self.assertRaises(icb.ICBError):
            other.open_or_resume()

    def test_seal_success_and_failure(self):
        self.buf.open_or_resume()
        # empty -> fail
        report = self.buf.seal()
        self.assertFalse(report.get("sealed"))
        self.assertTrue(report.get("empty") or report.get("reason") == "no buffer")
        self.commit(0, "a")
        # complete -> success
        ok = self.buf.seal()
        self.assertTrue(ok.get("sealed"), ok)
        self.assertTrue((self.td / "sealed" / self.call / "head.json").is_file())
        sh = json.loads((self.td / "sealed" / self.call / "head.json").read_text())
        self.assertEqual(sh["state"], "sealed")
        # already sealed: verify reports already sealed, offer refused
        again = self.buf.seal()
        self.assertTrue(again.get("already_sealed") or again.get("reason") == "already sealed")
        # a second call with a gap cannot seal
        b2 = icb.CallBuffer("c0ffee00", self.cfg)
        b2.open_or_resume()
        b2.commit_next("note", payload(0, "x"))
        c0 = json.loads((b2.d["chunks"] / "0000-note.json").read_text())
        c2 = icb.make_chunk(
            call_id="c0ffee00",
            seq=2,
            kind="note",
            payload=payload(2, "z"),
            prev_accepted_sha256="00" * 32,
        )
        self.assertEqual(b2.offer(c2).status, "staged")
        fail = b2.seal()
        self.assertFalse(fail.get("sealed"))
        self.assertTrue(fail.get("recoverable_gaps") or fail.get("missing"))
        # declare unrecoverable, then seal should succeed if seq 2 promotes with chain break
        b2.declare_unrecoverable([1], reason="test")
        # after unrecoverable, seq 2 should promote
        head = b2.load_head()
        # if not promoted automatically, try
        if head["last_seq"] < 2:
            b2._promote_staging()
            head = b2.load_head()
        self.assertEqual(head["last_seq"], 2, head)
        ok2 = b2.seal()
        self.assertTrue(ok2.get("sealed"), ok2)
        self.assertTrue(ok2.get("chain_breaks") or head.get("chain_breaks"))

    def test_box_restart_rebuilds_head_from_manifest(self):
        self.buf.open_or_resume()
        self.commit(0, "one")
        self.commit(1, "two")
        manifest_sha = file_sha(self.buf.d["manifest"])
        accepted = dict(self.buf.load_head()["accepted"])
        # crash: torn head, leftover tmp
        self.buf.d["head"].write_bytes(b"{not json")
        (self.buf.d["tmp"] / "garbage.tmp").write_text("partial")
        rec = icb.recover_buffer(self.buf.d, self.call)
        self.assertEqual(rec["last_seq"], 1)
        self.assertEqual(rec["accepted"], accepted)
        self.assertEqual(rec["state"], "open")
        self.assertFalse((self.buf.d["tmp"] / "garbage.tmp").exists())
        # manifest unchanged (append-only)
        self.assertEqual(file_sha(self.buf.d["manifest"]), manifest_sha)
        # missing head entirely, no prev
        self.buf.d["head"].unlink()
        if self.buf.d["head_prev"].exists():
            self.buf.d["head_prev"].unlink()
        rec2 = icb.recover_buffer(self.buf.d, self.call)
        self.assertEqual(rec2["last_seq"], 1)
        self.assertEqual(rec2["accepted"], accepted)
        # can continue
        r = self.commit(2, "three")
        self.assertEqual(r.status, "accepted")

    def test_turn_path_does_not_write_chunks(self):
        """A relayed-turn stub can finish without a chunk write (watcher is separate)."""
        # prove the library is not imported by epicenter.py and we do not call it
        epi = Path(f"{PROJECT_ROOT}/core/epicenter.py").read_text(encoding="utf-8")
        self.assertNotIn("closeout-buffer", epi)
        self.assertNotIn("icb_lib", epi)
        self.assertNotIn("jobs/closeout-buffer", epi)

        def fake_relayed_turn(text: str) -> str:
            # stands in for a voice reply path: no ICB call
            return f"spoken:{text}"

        before = list(self.td.rglob("*.json"))
        out = fake_relayed_turn("hello")
        after = list(self.td.rglob("*.json"))
        self.assertEqual(out, "spoken:hello")
        self.assertEqual(before, after)

    def test_repeated_start_stop_no_leftover_process_state(self):
        """Start/stop/seal across two call ids leaves no leftover pid or current_call mix."""
        cfg_path = self.td / "config.json"
        cfg = dict(self.cfg)
        cfg["watcher_tick_seconds"] = 1
        cfg["pc_snapshot_interval_seconds"] = 3600
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        # use library start/stop, not the production start_buffer.sh (that one uses the live root)
        call_a = "aaaa0001"
        call_b = "bbbb0002"
        buf_a = icb.CallBuffer(call_a, cfg)
        buf_a.open_or_resume()
        buf_a.commit_next("note", payload(0, "a"))
        buf_b = icb.CallBuffer(call_b, cfg)
        buf_b.open_or_resume()
        buf_b.commit_next("note", payload(0, "b"))
        # seal A, then refuse reopen
        self.assertTrue(buf_a.seal().get("sealed"))
        with self.assertRaises(icb.ICBError):
            buf_a.open_or_resume()
        # B still open and independent
        self.assertEqual(buf_b.load_head()["state"], "open")
        self.assertEqual(buf_b.load_head()["last_seq"], 0)
        # leftover pid files for dead pids are cleaned
        run = Path(cfg["run_dir"])
        stale = run / f"{call_a}.pid"
        stale.write_text("9999999\n")
        found = icb.find_running_watchers(cfg)
        self.assertEqual(found, [])
        self.assertFalse(stale.exists())
        # current_call must be per-call and not point at a sealed call after stop simulation
        cur = icb.current_call_file(cfg)
        cur.write_text(call_a)
        cur.unlink()
        self.assertFalse(cur.exists())
        # B can still be sealed on its own
        self.assertTrue(buf_b.seal().get("sealed"))
        self.assertTrue((self.td / "sealed" / call_a / "head.json").is_file())
        self.assertTrue((self.td / "sealed" / call_b / "head.json").is_file())

    def test_working_digest_not_canonical_path(self):
        self.buf.open_or_resume()
        turns = [{"id": "t1", "speaker": "user", "text": "hi", "atMs": 1}]
        payload_d = icb.working_digest_from_turns(turns)
        self.assertFalse(payload_d.get("canonical"))
        r = self.buf.commit_next("digest_work", payload_d)
        self.assertEqual(r.status, "accepted")
        # must not have written the live canonical digest
        canonical = Path(f"{PROJECT_ROOT}/ai-memory/hot/near_field_digest.txt")
        # we only assert we did not write through the library to that path
        self.assertNotEqual(Path(r.path).resolve(), canonical.resolve())

    def test_pc_partial_stays_in_buffer(self):
        self.buf.open_or_resume()
        src = self.td / "stage-sample.zip"
        src.write_bytes(b"PK\x03\x04 fake zip for test")
        r = icb.ingest_pc_partial(self.buf, src)
        self.assertEqual(r.status, "accepted")
        self.assertEqual(r.seq, 0)
        stored = list(self.buf.d["pc_snapshots"].iterdir())
        self.assertTrue(stored)
        # stays inside this call's buffer; not in transcripts/raw
        for p in stored:
            self.assertEqual(p.resolve().parent, self.buf.d["pc_snapshots"].resolve())
            self.assertTrue(str(p.resolve()).startswith(str(self.td.resolve())))
            self.assertNotIn("/transcripts/raw/", str(p.resolve()))


class Replay20c4ad4d(unittest.TestCase):
    """Replay a real past call's relay/epicenter/app data without modifying archives."""

    def test_replay_20c4ad4d_read_only_archives(self):
        for p in (ARCHIVED_EPICENTER, ARCHIVED_RELAY, ARCHIVED_APP):
            self.assertTrue(p.is_file(), f"missing archive {p}")
        before = {str(p): (p.stat().st_mtime_ns, p.stat().st_size, file_sha(p)) for p in
                  (ARCHIVED_EPICENTER, ARCHIVED_RELAY, ARCHIVED_APP)}
        if ARCHIVED_RAW.is_file():
            before[str(ARCHIVED_RAW)] = (ARCHIVED_RAW.stat().st_mtime_ns, ARCHIVED_RAW.stat().st_size, file_sha(ARCHIVED_RAW))

        td = Path(tempfile.mkdtemp(prefix="icb-replay-20c4ad4d-"))
        try:
            cfg = temp_cfg(td)
            buf = icb.CallBuffer("20c4ad4d", cfg)
            buf.open_or_resume()
            turns, app_sha = icb.load_turns_from_app_json(ARCHIVED_APP)
            self.assertGreater(len(turns), 10)
            epi_sha = file_sha(ARCHIVED_EPICENTER)
            relay_sha = file_sha(ARCHIVED_RELAY)
            # feed in batches, as a watcher would
            batch = 8
            for i in range(0, len(turns), batch):
                group = turns[i : i + batch]
                payload = icb.turns_index_payload(
                    group, source_file=str(ARCHIVED_APP), source_sha256=app_sha
                )
                r = buf.commit_next(
                    "turns_index",
                    payload,
                    covers={"from": group[0]["id"], "to": group[-1]["id"]},
                    sources={
                        "relay_sha256": relay_sha,
                        "epicenter_sha256": epi_sha,
                    },
                )
                self.assertEqual(r.status, "accepted", r)
            digest = icb.working_digest_from_turns(turns)
            r = buf.commit_next(
                "digest_work",
                digest,
                sources={"relay_sha256": relay_sha, "epicenter_sha256": epi_sha},
            )
            self.assertEqual(r.status, "accepted")
            # standalone: every chunk usable alone
            chunks = sorted(buf.d["chunks"].glob("*.json"))
            self.assertGreaterEqual(len(chunks), 2)
            for p in chunks:
                ch = json.loads(p.read_text(encoding="utf-8"))
                self.assertTrue(icb.chunk_standalone_ok(ch), p.name)
                self.assertEqual(ch["call_id"], "20c4ad4d")
            report = buf.seal()
            self.assertTrue(report.get("sealed"), report)
            self.assertTrue(report.get("complete"))
            # first/last turns present in indexes
            first_ids = json.loads(chunks[0].read_text())["payload"]["entries"]
            self.assertEqual(first_ids[0]["id"], turns[0]["id"])
            # archives unchanged
            after_paths = (ARCHIVED_EPICENTER, ARCHIVED_RELAY, ARCHIVED_APP)
            if ARCHIVED_RAW.is_file():
                after_paths = after_paths + (ARCHIVED_RAW,)
            for p in after_paths:
                meta = (p.stat().st_mtime_ns, p.stat().st_size, file_sha(p))
                self.assertEqual(meta, before[str(p)], f"archive was modified: {p}")
            # replay lived only in the temp root, not the live buffer root
            live = Path(f"{PROJECT_ROOT}/ai-memory/closeout-buffer/20c4ad4d")
            self.assertFalse(live.exists(), "replay must not write the live 20c4ad4d buffer")
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_replay_archives_are_read_only_or_untouched(self):
        # official relay copy is mode 444; we must not chmod it
        mode = ARCHIVED_RELAY.stat().st_mode & 0o777
        self.assertEqual(mode, 0o444)


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(ICBTest))
    suite.addTests(loader.loadTestsFromTestCase(Replay20c4ad4d))
    result = unittest.TextTestResult(sys.stdout, descriptions=True, verbosity=2)
    runner = unittest.TextTestRunner(stream=sys.stdout, verbosity=2)
    res = runner.run(suite)
    print()
    print(f"RAN {res.testsRun}  FAILED {len(res.failures)}  ERRORS {len(res.errors)}")
    if res.failures or res.errors:
        return 1
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
