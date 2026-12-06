#!/usr/bin/env python3
"""Always-on PC helper: listen for sealed start/status commands and keep the audio sender running.

Built 2026-11-27, about 4:58 PM MST, at Drayden's direction on voice call 7af6abd8.
Sender auto-restart added 2026-11-27, about 5:25 PM MST, after the 4:52 PM silent death of
audio_features_pc.py (no STOP file, no error; cloudflared was left running and the box got HTTP 502).

This is a tiny process that should be started at Windows logon (see install_pipe_helper.ps1).
It listens on a sealed ntfy topic derived from features_token.txt, the same token as the
audio door, but a different topic label than tunnel-address posts (pipe_control.py).

Commands (from the box, signed and encrypted):
  start   launch start_features.bat if audio_features_pc.py is not already running
  status  reply with whether the sender is running

Local supervisor (this process, no box command required):
  If audio_features_pc.py dies while no STOP file and no Guest pause are set, launch
  start_features.bat. This is the owner of sender-process restart. A HELPER_STOP file
  stops the helper (and therefore the supervisor). A STOP file (stop_features.bat) means
  the sender was stopped on purpose and must not be restarted. GUEST_HERE is a pause, not
  a stop; the supervisor still will not start a sender that is already gone while the
  pause is on.

A powered-off PC cannot be started remotely. This helper only works while the PC is on
and the user is logged in (or the scheduled task is running).

Stdlib only. Uses this folder's .venv Python if the scheduled task points at it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]
import pipe_control  # noqa: E402

TOKEN_PATH = HERE / "features_token.txt"
LOG = HERE / "pipe_helper.log"
PID_FILE = HERE / "pipe_helper.pid"
SENDER_NEEDLE = "audio_features_pc.py"
START_BAT = HERE / "start_features.bat"
STOP_FILE = HERE / "HELPER_STOP"
SENDER_STOP = HERE / "STOP"
SUPERVISE_INTERVAL_S = 5.0
SUPERVISE_RETRY_S = 15.0
# 2026-11-27 ~7:10 PM MST: the PC audio sender (audio_features_pc.py) is RETIRED; the browser capture page is the source.
# Supervision is off so nothing restarts it. To bring the old pipe back: set True (and remove the STOP file).
SENDER_SUPERVISION = False


def iso():
    # Local PC clock, labeled for logs; Iris reports times in America/Phoenix.
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    line = f"{iso()} | {msg}\n"
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass
    try:
        print(line, end="", flush=True)
    except Exception:          # pythonw.exe has no stdout (2026-11-27: the helper now runs windowless)
        pass


def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if h:
                ctypes.windll.kernel32.CloseHandle(h)
                return True
            return False
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def other_helper_pid():
    """Pid of another live pipe_helper.py, or None."""
    try:
        old = int(PID_FILE.read_text(encoding="utf-8").strip()) if PID_FILE.is_file() else 0
    except (OSError, ValueError):
        old = 0
    if old and old != os.getpid() and pid_alive(old):
        return old
    return None


def load_token():
    try:
        t = TOKEN_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return t if len(t) >= 32 else None


def _pids_from_text(out):
    pids = []
    for raw in (out or "").split():
        raw = raw.strip().strip(",")
        if raw.isdigit():
            pids.append(int(raw))
    return pids


def _windows_pids_cim():
    """Get-CimInstance with a WMI filter (no $_). This is the listing that works on this PC."""
    out = subprocess.check_output(
        ["powershell", "-NoProfile", "-Command", "Get-CimInstance -ClassName Win32_Process -Filter 'CommandLine LIKE ''%audio_features_pc.py%''' | Select-Object -ExpandProperty ProcessId"],
        stderr=subprocess.DEVNULL, text=True, timeout=10,
    )
    return _pids_from_text(out)


def _windows_pids_wmic():
    out = subprocess.check_output(
        ["wmic", "process", "where",
         "commandline like '%audio_features_pc.py%'",
         "get", "ProcessId,CommandLine", "/format:csv"],
        stderr=subprocess.DEVNULL, text=True, timeout=8,
    )
    return _pids_from_text(out)


def sender_pids_query():
    """Return (pids, query_ok). query_ok is False if the process listing itself failed.

    The supervisor must not start a second sender when the listing failed; only when
    it positively sees zero sender processes. On Windows, try Get-CimInstance first
    (verified 2026-11-27), then WMIC. An empty result from one tool is not trusted
    until the other has also been tried; both failing is query_ok=False.
    """
    if os.name == "nt":
        found_empty = 0
        errors = 0
        for fn in (_windows_pids_cim, _windows_pids_wmic):
            try:
                pids = fn()
            except (subprocess.SubprocessError, FileNotFoundError, OSError):
                errors += 1
                continue
            if pids:
                return pids, True
            found_empty += 1
        # Only treat as "no sender" if every tool succeeded and all were empty.
        # An empty listing from one tool plus a failure from the other is not trusted.
        if found_empty and errors == 0:
            return [], True
        return [], False
    # Linux (tests / box): look in /proc
    pids = []
    me = str(os.getpid())
    proc = Path("/proc")
    if not proc.is_dir():
        return [], False
    for d in proc.iterdir():
        if not d.name.isdigit() or d.name == me:
            continue
        try:
            cmd = (d / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore")
        except OSError:
            continue
        if SENDER_NEEDLE in cmd and "pipe_helper.py" not in cmd:
            pids.append(int(d.name))
    return pids, True


def sender_pids():
    """Process ids of a running audio_features_pc.py, if any. Empty if none or if the listing failed."""
    pids, _ok = sender_pids_query()
    return pids


def guest_here(root=None):
    return ((root or HERE) / "GUEST_HERE").is_file()


def start_sender():
    pids = sender_pids()
    if pids:
        return {"started": False, "already_running": True, "pids": pids}
    if not START_BAT.is_file():
        return {"started": False, "error": "start_features.bat missing"}
    if os.name == "nt":
        # Reuse the existing approved launcher. cwd is this folder.
        subprocess.Popen(["cmd", "/c", str(START_BAT)], cwd=str(HERE),
                         close_fds=True, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0) or 0x00000010)
    else:
        # Box/test path: do not actually start the live sender from here.
        return {"started": False, "error": "not_windows"}
    time.sleep(2.0)
    pids = sender_pids()
    return {"started": bool(pids), "already_running": False, "pids": pids}


def maybe_restart_sender(state=None, now=None, start_fn=None, pids_query=None, here=None):
    """Restart the sender if its process is gone, and no STOP file and no Guest pause are set.

    Returns a dict describing the action. Never starts a second copy when a listing
    already shows a sender, or when the listing itself failed.
    """
    now = time.time() if now is None else float(now)
    state = state if state is not None else {}
    root = here or HERE
    if (root / "HELPER_STOP").is_file() or (root / "STOP").is_file() or (root / "GUEST_HERE").is_file():
        return {"skipped": "stop_or_guest"}
    query = pids_query or sender_pids_query
    pids, ok = query()
    if not ok:
        return {"skipped": "pid_query_failed"}
    if pids:
        return {"skipped": "already_running", "pids": pids}
    last = state.get("auto_restart_at")
    if last is not None and (now - float(last)) < SUPERVISE_RETRY_S:
        return {"skipped": "retry_wait"}
    result = (start_fn or start_sender)()
    state["auto_restart_at"] = now
    log(
        "sender not running (no STOP, no Guest pause, pid query ok and empty); auto-restart: "
        + json.dumps({k: result.get(k) for k in result if k != "pids"})
    )
    return {"auto_restart": result}


def supervise_loop(stop=None, state=None, start_fn=None, pids_query=None, here=None, interval=None):
    """Background loop. interval is overridable for tests."""
    log("sender supervisor on: will restart audio_features_pc.py if it dies with no STOP and no Guest pause")
    state = state if state is not None else {}
    wait = float(interval if interval is not None else SUPERVISE_INTERVAL_S)
    while True:
        if stop is not None and Path(stop).exists():
            return
        try:
            maybe_restart_sender(state, start_fn=start_fn, pids_query=pids_query, here=here)
        except Exception as e:
            log(f"supervisor error: {type(e).__name__}: {e}")
        slept = 0.0
        while slept < wait:
            if stop is not None and Path(stop).exists():
                return
            step = min(0.5, wait - slept)
            time.sleep(step)
            slept += step


def status_obj(extra=None):
    pids, ok = sender_pids_query()
    d = {
        "sender_retired": not SENDER_SUPERVISION,
        "running": bool(pids),
        "pids": pids,
        "pid_query_ok": ok,
        "guest_here": guest_here(),
        "start_bat": START_BAT.is_file(),
        "host": os.environ.get("COMPUTERNAME") or os.uname().nodename,
    }
    if extra:
        d.update(extra)
    return d


DUTIES = None


def handle_cmd(token, obj, start_fn=None):
    cmd = obj.get("cmd")
    if obj.get("type") != "cmd" or cmd not in pipe_control.CMDS:
        return None
    extra = {"reply_to": obj.get("nonce"), "cmd": cmd}
    if cmd in ("start", "call_end") and not SENDER_SUPERVISION and DUTIES is not None and start_fn is None:
        DUTIES.on_cmd(cmd)          # call open / end drives the capture-page duties; the old sender is not started
        extra["cortex"] = DUTIES.watch["call_open"]
    elif cmd == "start":
        result = (start_fn or start_sender)()
        extra.update(result)
        log("start command: " + json.dumps({k: result[k] for k in result if k != "pids"}))
    st = status_obj(extra)
    try:
        pipe_control.publish_status(token, st, timeout=10)
    except Exception as e:
        log(f"status publish failed: {type(e).__name__}")
        st["publish_error"] = type(e).__name__
    return st


def listen_loop(token, stop=None):
    # since=20s on every (re)connect: a message sent while a connection was being (re)established is not lost;
    # repeats are dropped by nonce (2026-11-27: the first connection after a start once missed messages for ~2 min).
    url = f"{pipe_control.NTFY_BASE}/{pipe_control.topic(token)}/json?since=20s"
    seen = []
    log("helper listening for sealed start/status commands")
    state = {}
    if SENDER_SUPERVISION:
        threading.Thread(
            target=supervise_loop,
            kwargs={"stop": stop, "state": state},
            name="sender-supervisor",
            daemon=True,
        ).start()
    else:
        log("sender supervision OFF (audio_features_pc.py retired 2026-11-27)")
    import cortex_duties  # noqa: E402
    global DUTIES
    DUTIES = cortex_duties.Duties()
    threading.Thread(target=DUTIES.loop, kwargs={"stop_file": stop}, name="cortex-duties", daemon=True).start()
    while True:
        if stop is not None and Path(stop).exists():
            log("stop file seen; exiting")
            return
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/x-ndjson"})
            with urllib.request.urlopen(req, timeout=45) as r:
                for raw in r:
                    if stop is not None and Path(stop).exists():
                        log("stop file seen; exiting")
                        return
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line:
                        continue
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if m.get("event") != "message":
                        continue
                    obj = pipe_control.unseal(token, m.get("message") or "")
                    if not obj:
                        continue
                    if obj.get("type") == "cmd":
                        n = obj.get("nonce")
                        if n and n in seen:
                            continue
                        if n:
                            seen.append(n)
                            del seen[:-50]
                        handle_cmd(token, obj)
        except Exception as e:
            log(f"listen loop error: {type(e).__name__}; retry in 5 s")
            time.sleep(5)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["selftest"]:
        # Local crypto + already-running path, no network, no sender launch.
        tok = "e" * 64
        now = time.time()
        msg = pipe_control.seal(tok, {"type": "cmd", "cmd": "status", "t": now, "nonce": "n"})
        obj = pipe_control.unseal(tok, msg)
        assert obj and obj["cmd"] == "status"
        called = {"n": 0}

        def fake_start():
            called["n"] += 1
            return {"started": True, "already_running": False, "pids": [1]}

        # handle_cmd would publish; skip network by checking sender_pids only
        st = status_obj()
        print(json.dumps({"selftest": "ok", "status": st, "unsealed": True}, default=str))
        return 0
    token = load_token()
    if not token:
        log("features_token.txt missing or too short; exiting")
        return 2
    existing = other_helper_pid()
    if existing:
        log(f"another helper is already running (pid {existing}); exiting")
        return 0
    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass
    try:
        listen_loop(token, stop=STOP_FILE)
    finally:
        try:
            if PID_FILE.is_file():
                PID_FILE.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
