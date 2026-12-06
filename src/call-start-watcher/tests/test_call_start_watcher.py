#!/usr/bin/env python3
"""Tests for the call-start watcher. Stdlib only, no pytest.

Uses a temp fixture for pipe out, voice-calls, drop, and auto root.
A stub start_buffer command records invocations and prints a fake pid.
Does not touch live call buffers unless --integration is passed, in
which case it starts and then stops a throwaway call id and deletes
the test artifacts.
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

JOB = Path(f"{PROJECT_ROOT}/jobs/call-start-watcher")
sys.path.insert(0, str(JOB))
import call_start_watcher as csw  # noqa: E402

TZ = ZoneInfo("America/Phoenix")
PASS = 0
FAIL = 0
ERRORS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        msg = f"  FAIL  {name}" + (f" — {detail}" if detail else "")
        print(msg)
        ERRORS.append(msg)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def fixture(tmp: Path) -> dict:
    out = tmp / "out"
    voice = tmp / "voice-calls"
    drop = tmp / "drop"
    auto = tmp / "auto"
    buf = tmp / "buffer"
    snap = tmp / "snapshots"
    logs = tmp / "logs"
    recv = tmp / "receiver"
    stub_log = tmp / "start_buffer_invocations.jsonl"
    stub = tmp / "stub_start_buffer.sh"
    write(
        stub,
        "#!/usr/bin/env bash\n"
        f"echo \"started close-out buffer watcher\"\n"
        f"echo \"  call:     $1\"\n"
        f"echo \"  pid:      4242\"\n"
        f"echo '{{\"call\":\"'$1'\",\"at\":\"'$(date -Iseconds)'\"}}' >> '{stub_log}'\n"
        f"mkdir -p '{buf}/'$1\n"
        "exit 0\n",
    )
    stub.chmod(0o755)
    stub_log.write_text("", encoding="utf-8")
    epi_log = tmp / "epicenter_open_invocations.jsonl"
    epi_stub = tmp / "stub_epicenter_open.sh"
    write(
        epi_stub,
        "#!/usr/bin/env bash\n"
        f"echo \"opened epicenter $*\"\n"
        f"printf '%s\\n' \"$*\" >> '{epi_log}'\n"
        "exit 0\n",
    )
    epi_stub.chmod(0o755)
    epi_log.write_text("", encoding="utf-8")
    for d in (out, voice, drop, auto, buf, snap, logs, recv):
        d.mkdir(parents=True, exist_ok=True)
    # a previous-call snapshot so the pending note has something to name
    write(snap / "snapshot_c79a4e76.txt", "previous call snapshot (fixture)\n")
    cfg = {
        "poll_seconds": 0.2,
        "lookback_seconds": 180,
        "audio_pipe_out": str(out),
        "box_watcher_log": str(recv / "box_watcher.log"),
        "voice_calls_dirs": [str(voice)],
        "drop_dir": str(drop),
        "auto_root": str(auto),
        "buffer_root": str(buf),
        "snapshot_dir": str(snap),
        "start_buffer_cmd": [str(stub)],
        "typical_pipe_lag_seconds": 7,
        "match_window_before_seconds": 5,
        "match_window_after_seconds": 180,
        "log_path": str(logs / "watcher.log"),
        "lock_path": str(tmp / "watcher.lock"),
        "epicenter_open_at_notify": False,
        "epicenter_open_cmd": [str(epi_stub)],
    }
    write(recv / "box_watcher.log", "2026-11-19T12:00:00-07:00  box watcher up; waiting\n")
    return {
        "cfg": cfg,
        "out": out,
        "voice": voice,
        "drop": drop,
        "auto": auto,
        "buf": buf,
        "snap": snap,
        "recv": recv,
        "stub_log": stub_log,
        "epi_log": epi_log,
        "epi_stub": epi_stub,
        "tmp": tmp,
    }


def session_name(dt: datetime) -> str:
    return "pc-" + dt.strftime("%Y%m%d-%H%M%S")


def new_watcher(fx: dict) -> csw.Watcher:
    w = csw.Watcher(fx["cfg"])
    w.load_state()
    return w


def test_bootstrap_ignores_history(fx: dict) -> None:
    # old session and old call file should not become "live"
    old_clock = datetime.now(TZ) - timedelta(hours=2)
    sid = session_name(old_clock)
    (fx["out"] / sid).mkdir()
    write(fx["out"] / sid / "lines.jsonl", "{}\n")
    started = int((old_clock.timestamp() - 7) * 1000)
    ended = started + 600_000
    body = {
        "startedAtMs": started,
        "endedAtMs": ended,
        "ending": "hung-up",
        "turns": [],
    }
    write(fx["voice"] / "call-aaaa0001-1111-2222-3333-444444444444.json", json.dumps(body))
    w = new_watcher(fx)
    w.bootstrap_seen()
    w.state["bootstrapped"] = True
    w.tick()
    rec = w.state["seen_sessions"].get(sid)
    check("historical session marked historical", bool(rec and rec.get("status") == "historical"), str(rec))
    check("historical session did not start a buffer", w.state.get("started_buffers") == {})
    inv = fx["stub_log"].read_text().strip()
    check("stub start_buffer not invoked on history", inv == "")


def test_pipe_start_writes_pending_without_buffer(fx: dict) -> None:
    w = new_watcher(fx)
    w.bootstrap_seen()
    w.state["bootstrapped"] = True
    w.save_state()
    now = datetime.now(TZ)
    sid = session_name(now)
    (fx["out"] / sid).mkdir()
    write(
        fx["recv"] / "box_watcher.log",
        fx["recv"].joinpath("box_watcher.log").read_text()
        + f"{now.isoformat(timespec='seconds')}  start {sid}: receiver pid 99 -> host…\n",
    )
    w.tick()
    rec = w.state["seen_sessions"].get(sid)
    check("new session is live", bool(rec and rec.get("status") == "live"), str(rec))
    check("call8 still unknown", not rec.get("call8") if rec else False, str(rec))
    pending = Path(fx["cfg"]["auto_root"]) / "pending_start_steps.txt"
    check("pending_start_steps.txt exists", pending.is_file())
    text = pending.read_text() if pending.is_file() else ""
    check("pending note names the session", sid in text, text[:200])
    check("pending note says call id not yet known", "NOT YET KNOWN" in text, text)
    check("pending note names previous snapshot", "snapshot_c79a4e76.txt" in text, text)
    check("buffer was not started before call8", w.state.get("started_buffers") == {})
    inv = fx["stub_log"].read_text().strip()
    check("stub start_buffer not invoked before notify", inv == "")
    cur = json.loads((Path(fx["cfg"]["auto_root"]) / "current.json").read_text())
    check("current.json lists the live session", any(s.get("session") == sid for s in cur.get("live_sessions", [])), str(cur))


def test_notify_starts_buffer_once(fx: dict) -> None:
    w = new_watcher(fx)
    w.bootstrap_seen()
    w.state["bootstrapped"] = True
    now = datetime.now(TZ)
    sid = session_name(now)
    (fx["out"] / sid).mkdir()
    w.tick()
    # notify via drop file
    write(fx["drop"] / "0a11e570", json.dumps({"call8": "0a11e570"}))
    w.tick()
    rec = w.state["started_buffers"].get("0a11e570")
    check("buffer started after notify", bool(rec and rec.get("ok")), str(rec))
    check("started buffer pid recorded", bool(rec and rec.get("pid") == 4242), str(rec))
    check("session bound to call8", w.state["seen_sessions"].get(sid, {}).get("call8") == "0a11e570")
    auto = Path(fx["cfg"]["buffer_root"]) / "0a11e570" / "call_start_auto.json"
    check("call_start_auto.json written", auto.is_file(), str(auto))
    if auto.is_file():
        doc = json.loads(auto.read_text())
        check("auto record has detection time", bool(doc.get("detected_at")))
        check("auto record has source", "audio-pipe" in str(doc.get("source")), str(doc))
        check("auto record has latency", doc.get("latency_seconds") is not None, str(doc))
        check("auto record names snapshot", "snapshot_c79a4e76.txt" in str(doc.get("snapshot_to_read")), str(doc))
    inv = [ln for ln in fx["stub_log"].read_text().splitlines() if ln.strip()]
    check("stub invoked once", len(inv) == 1, str(inv))
    # idempotent second notify
    write(fx["drop"] / "0a11e570.notify2", "0a11e570\n")
    w.tick()
    inv2 = [ln for ln in fx["stub_log"].read_text().splitlines() if ln.strip()]
    check("second notify is idempotent", len(inv2) == 1, str(inv2))
    pending = (Path(fx["cfg"]["auto_root"]) / "pending_start_steps.txt").read_text()
    check("pending note says buffer already running", "already running" in pending, pending)
    epi = [ln for ln in fx["epi_log"].read_text().splitlines() if ln.strip()]
    check("toggle off does not open epicenter on notify", epi == [], str(epi))


def test_end_marker_does_not_seal(fx: dict) -> None:
    w = new_watcher(fx)
    w.bootstrap_seen()
    w.state["bootstrapped"] = True
    now = datetime.now(TZ)
    sid = session_name(now)
    (fx["out"] / sid).mkdir()
    w.tick()
    write(fx["drop"] / "0a11e571", "0a11e571\n")
    w.tick()
    # append stop line
    with (fx["recv"] / "box_watcher.log").open("a") as fh:
        fh.write(f"{now.isoformat(timespec='seconds')}  stop {sid} announced (receiver exits on the sender's bye)\n")
    w.tick()
    rec = w.state["seen_sessions"].get(sid)
    check("session marked ended", bool(rec and rec.get("status") == "ended"), str(rec))
    end = Path(fx["cfg"]["buffer_root"]) / "0a11e571" / "call_end_auto.json"
    check("call_end_auto.json written", end.is_file(), str(end))
    if end.is_file():
        doc = json.loads(end.read_text())
        check("end marker says it did not seal", "did not seal" in doc.get("notes", "").lower(), str(doc))
    # no seal artifacts
    check("no sealed/ directory for test call", not (Path(fx["cfg"]["buffer_root"]) / "sealed" / "0a11e571").exists())
    head = Path(fx["cfg"]["buffer_root"]) / "0a11e571" / "head.json"
    check("did not write a seal head.json", not head.is_file())


def test_hangup_json_does_not_start_buffer(fx: dict) -> None:
    w = new_watcher(fx)
    w.bootstrap_seen()
    w.state["bootstrapped"] = True
    w.tick()
    now = datetime.now(TZ)
    started = int((now.timestamp() - 600) * 1000)
    ended = int(now.timestamp() * 1000)
    body = {
        "startedAtMs": started,
        "endedAtMs": ended,
        "ending": "hung-up",
        "turns": [{"id": "t1", "atMs": started, "speaker": "user", "text": "hi"}],
    }
    write(fx["voice"] / "call-0dead00d-aaaa-bbbb-cccc-ddddeeeeffff.json", json.dumps(body))
    before = fx["stub_log"].read_text()
    w.tick()
    after = fx["stub_log"].read_text()
    check("hangup JSON did not invoke start_buffer", after == before, after)
    check("0dead00d not in started_buffers", "0dead00d" not in w.state.get("started_buffers", {}))
    end = Path(fx["cfg"]["auto_root"]) / "sessions" / "call-0dead00d.end.json"
    alt = Path(fx["cfg"]["buffer_root"]) / "0dead00d" / "call_end_auto.json"
    check("hangup end marker written somewhere", end.is_file() or alt.is_file(), f"end={end.is_file()} alt={alt.is_file()}")


def test_lookback_picks_up_fresh_session(fx: dict) -> None:
    # session created 20s ago, no matching ended call, should be treated as live
    clock = datetime.now(TZ) - timedelta(seconds=20)
    sid = session_name(clock)
    (fx["out"] / sid).mkdir()
    write(fx["out"] / sid / "lines.jsonl", "{}\n")
    os.utime(fx["out"] / sid, None)  # now
    w = new_watcher(fx)
    w.bootstrap_seen()
    check(
        "fresh session not marked historical at bootstrap",
        sid not in w.state["seen_sessions"] or w.state["seen_sessions"][sid].get("status") != "historical",
        str(w.state["seen_sessions"].get(sid)),
    )
    w.state["bootstrapped"] = True
    w.tick()
    rec = w.state["seen_sessions"].get(sid)
    check("lookback session becomes live on first tick", bool(rec and rec.get("status") == "live"), str(rec))


def test_epicenter_open_off_does_not_invoke_stub(fx: dict) -> None:
    """Same as the live default: toggle off, notify starts the buffer only."""
    w = new_watcher(fx)
    w.bootstrap_seen()
    w.state["bootstrapped"] = True
    now = datetime.now(TZ)
    sid = session_name(now)
    (fx["out"] / sid).mkdir()
    w.tick()
    write(fx["drop"] / "0b22f680", "0b22f680\n")
    w.tick()
    rec = w.state["started_buffers"].get("0b22f680")
    check("buffer started with toggle off", bool(rec and rec.get("ok")), str(rec))
    check("no epicenter_open record when off", "epicenter_open" not in (rec or {}), str(rec))
    epi = [ln for ln in fx["epi_log"].read_text().splitlines() if ln.strip()]
    check("epicenter stub not invoked when off", epi == [], str(epi))


def test_epicenter_open_on_runs_once_after_buffer_start(fx: dict) -> None:
    fx["cfg"]["epicenter_open_at_notify"] = True
    w = new_watcher(fx)
    w.bootstrap_seen()
    w.state["bootstrapped"] = True
    now = datetime.now(TZ)
    sid = session_name(now)
    (fx["out"] / sid).mkdir()
    w.tick()
    write(fx["drop"] / "0b22f681", "0b22f681\n")
    w.tick()
    rec = w.state["started_buffers"].get("0b22f681")
    check("buffer started with toggle on", bool(rec and rec.get("ok")), str(rec))
    opened = (rec or {}).get("epicenter_open") or {}
    check("epicenter open recorded ok", bool(opened.get("ok")), str(opened))
    epi = [ln for ln in fx["epi_log"].read_text().splitlines() if ln.strip()]
    check("epicenter stub invoked once", len(epi) == 1, str(epi))
    check("epicenter stub received --call", "--call 0b22f681" in (epi[0] if epi else ""), str(epi))
    # second notify is idempotent for both buffer and epicenter
    write(fx["drop"] / "0b22f681.notify2", "0b22f681\n")
    w.tick()
    epi2 = [ln for ln in fx["epi_log"].read_text().splitlines() if ln.strip()]
    check("second notify does not re-open epicenter", len(epi2) == 1, str(epi2))


def test_epicenter_open_on_skipped_when_start_buffer_fails(fx: dict) -> None:
    fail = fx["tmp"] / "fail_start_buffer.sh"
    write(fail, "#!/usr/bin/env bash\necho start failed\nexit 1\n")
    fail.chmod(0o755)
    fx["cfg"]["start_buffer_cmd"] = [str(fail)]
    fx["cfg"]["epicenter_open_at_notify"] = True
    w = new_watcher(fx)
    w.bootstrap_seen()
    w.state["bootstrapped"] = True
    now = datetime.now(TZ)
    sid = session_name(now)
    (fx["out"] / sid).mkdir()
    w.tick()
    write(fx["drop"] / "0b22f682", "0b22f682\n")
    w.tick()
    rec = w.state["started_buffers"].get("0b22f682")
    check("start_buffer failure is recorded", bool(rec) and not rec.get("ok"), str(rec))
    check("no epicenter_open record on failure", "epicenter_open" not in (rec or {}), str(rec))
    epi = [ln for ln in fx["epi_log"].read_text().splitlines() if ln.strip()]
    check("epicenter stub not invoked when start_buffer fails", epi == [], str(epi))


def test_live_config_ships_epicenter_open_off(fx: dict) -> None:
    live = json.loads((JOB / "config.json").read_text())
    check("live epicenter_open_at_notify is false", live.get("epicenter_open_at_notify") is False, str(live.get("epicenter_open_at_notify")))


def run_unit() -> int:
    print("== unit tests (temp fixture) ==")
    cases = [
        test_bootstrap_ignores_history,
        test_pipe_start_writes_pending_without_buffer,
        test_notify_starts_buffer_once,
        test_end_marker_does_not_seal,
        test_hangup_json_does_not_start_buffer,
        test_lookback_picks_up_fresh_session,
        test_epicenter_open_off_does_not_invoke_stub,
        test_epicenter_open_on_runs_once_after_buffer_start,
        test_epicenter_open_on_skipped_when_start_buffer_fails,
        test_live_config_ships_epicenter_open_off,
    ]
    for fn in cases:
        tmp = Path(tempfile.mkdtemp(prefix="csw-test-"))
        try:
            print(f"-- {fn.__name__}")
            fn(fixture(tmp))
        except Exception:
            global FAIL
            FAIL += 1
            err = traceback.format_exc()
            print(f"  ERROR {fn.__name__}\n{err}")
            ERRORS.append(f"ERROR {fn.__name__}: {err}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return 0


def run_integration() -> int:
    """Optional: call the real start_buffer.sh with a throwaway id, then clean up."""
    print("== integration (real start_buffer.sh, cleaned up after) ==")
    call8 = "00a11e57"
    buf = Path(f"{PROJECT_ROOT}/ai-memory/closeout-buffer") / call8
    sealed = Path(f"{PROJECT_ROOT}/ai-memory/closeout-buffer/sealed") / call8
    log = Path(f"{PROJECT_ROOT}/jobs/closeout-buffer/logs") / f"watcher-{call8}.log"
    pidf = Path(f"{PROJECT_ROOT}/jobs/closeout-buffer/run") / f"{call8}.pid"
    tmp = Path(tempfile.mkdtemp(prefix="csw-int-"))
    try:
        fx = fixture(tmp)
        # point start_buffer at the real command
        fx["cfg"]["start_buffer_cmd"] = [str(csw.START_BUFFER_SH)]
        fx["cfg"]["buffer_root"] = f"{PROJECT_ROOT}/ai-memory/closeout-buffer"
        w = new_watcher(fx)
        w.bootstrap_seen()
        w.state["bootstrapped"] = True
        now = datetime.now(TZ)
        sid = session_name(now)
        (fx["out"] / sid).mkdir()
        w.tick()
        write(fx["drop"] / call8, call8 + "\n")
        w.tick()
        rec = w.state["started_buffers"].get(call8)
        check("integration start_buffer ok", bool(rec and rec.get("ok")), str(rec))
        check("integration buffer dir exists", buf.is_dir())
        auto = buf / "call_start_auto.json"
        check("integration call_start_auto.json exists", auto.is_file())
        # stop the real closeout watcher
        stop = subprocess.run(
            [f"{PROJECT_ROOT}/jobs/closeout-buffer/stop_buffer.sh", call8],
            capture_output=True,
            text=True,
        )
        check("integration stop_buffer rc=0", stop.returncode == 0, stop.stdout + stop.stderr)
    finally:
        # cleanup test artifacts; do not touch other call dirs
        try:
            subprocess.run(
                [f"{PROJECT_ROOT}/jobs/closeout-buffer/stop_buffer.sh", call8],
                capture_output=True,
                text=True,
            )
        except Exception:
            pass
        for p in (buf, sealed):
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)
        for p in (log, pidf):
            if p.exists():
                p.unlink()
        # current_call should not be left pointing at the test id
        cur = Path(f"{PROJECT_ROOT}/jobs/closeout-buffer/run/current_call")
        if cur.is_file() and cur.read_text().strip() == call8:
            cur.unlink()
        shutil.rmtree(tmp, ignore_errors=True)
        check("integration artifacts removed", (not buf.exists()) and (not sealed.exists()) and (not pidf.exists()))
    return 0


def main() -> int:
    run_unit()
    if "--integration" in sys.argv:
        run_integration()
    print()
    print(f"{PASS} passed, {FAIL} failed")
    if ERRORS:
        print("\n".join(ERRORS))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
