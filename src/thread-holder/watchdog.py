#!/usr/bin/env python3
"""External watchdog for the thread holder demon. Separate process; no cron, no Grok Bot routine.

Every PING_S seconds: is the demon alive, not stopped (state T), and is its heartbeat fresh (< STALE_S)?
If not: SIGKILL what is left and start a new instance, which boots from the last flush + WAL replay.
Scheduled graceful recycle every RECYCLE_H hours: SIGTERM -> demon flushes warm state and exits -> new instance boots
from that flush. Continuity lives in the file, not the uptime. A file named RECYCLE_NOW in state/ forces one recycle.
CLI: watchdog.py run | start | stop | status
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402

PING_S, STALE_S, RECYCLE_H, GRACE_S = 5.0, 20.0, 6.0, 30.0
WLOG = C.LOGS / "watchdog.log.jsonl"
FORCE = C.STATE / "RECYCLE_NOW"
_STOP = {"flag": False}


def wlog(event, **kw):
    C.append_fsync(WLOG, {"at": C.now_s(), "event": event, "pid": os.getpid(), **kw})


def alive(pid) -> bool:
    if not pid:
        return False
    st = C.proc_state(pid)
    return st is not None and st != "Z"


IRIS_AGENT = "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"


def clean_env() -> dict:
    """Minimal env for the demon/watchdog: no API keys or sandbox secrets. CURSOR_CONVERSATION_ID is passed through
    ONLY when it already is this Iris agent's id (i.e. Iris herself started the watchdog); it is never set or faked."""
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "USER") if k in os.environ}
    env.setdefault("TZ", "America/Phoenix")
    if os.environ.get("CURSOR_CONVERSATION_ID") == IRIS_AGENT:
        env["CURSOR_CONVERSATION_ID"] = IRIS_AGENT
    return env


def start_demon() -> int:
    out = open(C.LOGS / "thread_holder.stdout.log", "a")
    p = subprocess.Popen([sys.executable, str(HERE / "thread_holder.py"), "run"], stdout=out, stderr=out,
                         stdin=subprocess.DEVNULL, cwd=str(HERE), start_new_session=True, env=clean_env())
    for _ in range(50):
        if C.read_pid(C.PIDFILE) == p.pid:
            break
        time.sleep(0.1)
    return p.pid


def reap():
    try:
        while os.waitpid(-1, os.WNOHANG)[0] > 0:
            pass
    except ChildProcessError:
        pass


def kill_hard(pid):
    try:
        os.kill(pid, signal.SIGCONT)
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    for _ in range(50):
        reap()
        if not alive(pid):
            return
        time.sleep(0.1)


def recycle(pid, why) -> int:
    wlog("recycle_begin", old_pid=pid, why=why)
    before = C.load_state().get("flushed_at")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    t0 = time.time()
    while alive(pid) and time.time() - t0 < GRACE_S:
        reap()
        time.sleep(0.2)
    graceful = not alive(pid)
    if not graceful:
        kill_hard(pid)
    st = C.load_state()
    flushed = st.get("flushed_at") != before and str(st.get("flushed_by", "")).endswith(str(pid))
    new = start_demon()
    ok = graceful and flushed
    wlog("recycle_done" if ok else "recycle_failed", old_pid=pid, new_pid=new, graceful=graceful,
         flush_seen=flushed, flushed_at=st.get("flushed_at"), last_sha=st.get("last_sha"))
    return new


def run() -> int:
    signal.signal(signal.SIGTERM, lambda s, f: _STOP.__setitem__("flag", True))
    C.write_pid(C.WD_PIDFILE)
    wlog("watchdog_boot", ping_s=PING_S, stale_s=STALE_S, recycle_h=RECYCLE_H)
    last_recycle = time.time()
    started_once = False
    while not _STOP["flag"]:
        reap()
        pid = C.read_pid(C.PIDFILE)
        hb = C.read_heartbeat() or {}
        st = C.proc_state(pid) if pid else None
        age = time.time() - float(hb.get("at") or 0)
        if not alive(pid):
            new = start_demon()
            first = not started_once
            wlog("initial_start" if first else "restart",
                 reason="watchdog boot" if first else f"demon not running (pid {pid})", new_pid=new)
        elif st == "T" or age > STALE_S or hb.get("pid") != pid:
            kill_hard(pid)
            new = start_demon()
            wlog("restart", reason=f"demon silent/frozen (pid {pid}, state {st}, heartbeat age {age:.0f}s)", new_pid=new)
        elif FORCE.exists() or time.time() - last_recycle > RECYCLE_H * 3600:
            forced = FORCE.exists()
            try:
                FORCE.unlink()
            except FileNotFoundError:
                pass
            recycle(pid, "forced (RECYCLE_NOW)" if forced else f"scheduled every {RECYCLE_H} h")
            last_recycle = time.time()
        started_once = True
        for _ in range(int(PING_S * 10)):
            if _STOP["flag"]:
                break
            time.sleep(0.1)
    wlog("watchdog_stop")
    try:
        C.WD_PIDFILE.unlink()
    except Exception:
        pass
    return 0


def main(argv=None) -> int:
    a = (argv if argv is not None else sys.argv[1:]) or ["status"]
    if a[0] == "run":
        return run()
    if a[0] == "start":
        if alive(C.read_pid(C.WD_PIDFILE)):
            print("watchdog already running", C.read_pid(C.WD_PIDFILE)); return 0
        out = open(C.LOGS / "watchdog.stdout.log", "a")
        p = subprocess.Popen([sys.executable, str(HERE / "watchdog.py"), "run"], stdout=out, stderr=out,
                             stdin=subprocess.DEVNULL, cwd=str(HERE), start_new_session=True, env=clean_env())
        print("watchdog started", p.pid); return 0
    if a[0] == "stop":
        wd = C.read_pid(C.WD_PIDFILE)
        if alive(wd):
            os.kill(wd, signal.SIGTERM)
        for _ in range(100):
            if not alive(wd):
                break
            time.sleep(0.1)
        d = C.read_pid(C.PIDFILE)
        if alive(d):
            os.kill(d, signal.SIGTERM)       # graceful flush
        for _ in range(300):
            if not alive(d):
                break
            time.sleep(0.1)
        print("stopped watchdog", wd, "demon", d); return 0
    print(json.dumps({"watchdog_pid": C.read_pid(C.WD_PIDFILE), "watchdog_alive": alive(C.read_pid(C.WD_PIDFILE)),
                      "demon_pid": C.read_pid(C.PIDFILE), "demon_alive": alive(C.read_pid(C.PIDFILE)),
                      "heartbeat": C.read_heartbeat()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
