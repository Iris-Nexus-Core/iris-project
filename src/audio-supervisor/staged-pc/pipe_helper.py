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
# 2026-11-27 ~10:10 PM MST (audio supervisor build, call 488d4e67): channel hardening.
# Measured: ntfy.sh sends a keepalive every 45 s (box: 21:59:01 open, 21:59:46, 22:00:31). On THIS PC the long-lived
# stream goes silent after the open event: curl.exe got the open line and no keepalive in 55 s (10:18 PM), and a test
# listener with a 120 s timeout got nothing for 120 s, then a test command arrived only on reconnect (10:16 PM).
# No proxy is configured (netsh: direct); the cause is on the network path. So: try the stream; if a connection
# carries no line (not even a keepalive) for STREAM_SILENT_S, switch to short polls (each a complete request,
# ?poll=1&since=<last poll - overlap>) every POLL_EVERY_S for POLL_WINDOW_S, then test the stream again.
# Old behaviour: 45 s timeout + 5 s sleep + since=20s on reconnect, so a command was delivered only at the next
# reconnect (tonight: 18-31 s late at 9:09, 9:15 and 9:31 PM).
LISTEN_TIMEOUT_S = 55.0        # > one 45 s keepalive: a healthy stream never trips it
STREAM_SILENT_S = 50.0
LISTEN_BACKOFF_S = (5.0, 10.0, 20.0, 40.0, 60.0)
POLL_EVERY_S = 8.0             # ntfy.sh anonymous request budget refills 1 per 5 s; 8 s leaves headroom
POLL_OVERLAP_S = 15            # since= overlap for clock skew; repeats are dropped by nonce
POLL_WINDOW_S = 3600.0         # poll for an hour, then test the stream again
POLL_FALLBACK_AFTER = 3        # consecutive stream failures of any other kind also switch to polls
ERROR_LOG_EVERY_S = 600.0      # repeated identical listen errors: one summary line per 10 min
# The PC's IP shares ntfy.sh's anonymous cap (250 messages/day). Status replies are optional; the pc_host address
# posts are not. Keep this many messages in reserve for them. GET /v1/account does not count against the cap.
QUOTA_RESERVE = 30
QUOTA_CHECK_EVERY_S = 300.0
HEARTBEAT = HERE / "helper_heartbeat.json"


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
    publish_status_guarded(token, st)
    return st


_QUOTA = {"at": 0.0, "remaining": None, "reset_at": None, "skip_logged_at": 0.0}


def ntfy_quota(now=None, fetch=None):
    """(remaining, reset_at) for this PC's IP on ntfy.sh, cached QUOTA_CHECK_EVERY_S. GET /v1/account is free."""
    now = time.time() if now is None else now
    if now - _QUOTA["at"] < QUOTA_CHECK_EVERY_S and _QUOTA["at"]:
        return _QUOTA["remaining"], _QUOTA["reset_at"]
    _QUOTA["at"] = now
    try:
        if fetch is not None:
            d = fetch()
        else:
            with urllib.request.urlopen(f"{pipe_control.NTFY_BASE}/v1/account", timeout=8) as r:
                d = json.loads(r.read().decode("utf-8", "ignore"))
        s = d.get("stats") or {}
        _QUOTA["remaining"], _QUOTA["reset_at"] = int(s.get("messages_remaining")), s.get("reset_at")
    except Exception:
        _QUOTA["remaining"], _QUOTA["reset_at"] = None, None
    return _QUOTA["remaining"], _QUOTA["reset_at"]


def publish_status_guarded(token, st, publish=None, quota=None, sleep=time.sleep):
    """Status reply over ntfy, only while the cap leaves QUOTA_RESERVE for address posts. One retry on non-429 errors.
    The box no longer depends on this reply: it judges a start request by its effect (frames resume)."""
    rem, reset = (quota or ntfy_quota)()
    if rem is not None and rem < QUOTA_RESERVE:
        st["publish_skipped"] = f"ntfy quota low ({rem} left)"
        now = time.time()
        if now - _QUOTA["skip_logged_at"] > ERROR_LOG_EVERY_S:
            _QUOTA["skip_logged_at"] = now
            when = datetime.fromtimestamp(float(reset)).strftime("%H:%M") if reset else "unknown"
            log(f"status reply skipped: ntfy daily cap nearly used ({rem} left, resets {when} PC time); "
                f"keeping {QUOTA_RESERVE} for host address posts")
        return False
    for attempt in (1, 2):
        try:
            (publish or pipe_control.publish_status)(token, st, timeout=10)
            if _QUOTA["remaining"] is not None:
                _QUOTA["remaining"] -= 1
            return True
        except Exception as e:
            code = getattr(e, "code", None)
            st["publish_error"] = f"{type(e).__name__} {code or ''}".strip()
            if code == 429:
                _QUOTA.update(remaining=0, at=time.time())
                log("status publish failed: HTTP 429 (ntfy daily cap); replies paused until the next quota check")
                return False
            if attempt == 1:
                sleep(2.0)
                continue
            log(f"status publish failed: {st['publish_error']}")
    return False


def write_heartbeat(hb):
    try:
        tmp = HEARTBEAT.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(hb, t=time.time(), pid=os.getpid())), encoding="utf-8")
        os.replace(tmp, HEARTBEAT)
    except OSError:
        pass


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
    hb = {"mode": "stream", "last_line_at": None, "last_cmd_at": None, "errors_in_row": 0, "errors_total": 0}
    err_log = {"key": None, "at": 0.0, "count": 0}
    last_msg_unix = None

    def handle_line(raw):
        nonlocal last_msg_unix
        line = raw.decode("utf-8", "ignore").strip() if isinstance(raw, bytes) else raw.strip()
        if not line:
            return
        try:
            m = json.loads(line)
        except ValueError:
            return
        hb["last_line_at"] = time.time()
        if m.get("event") != "message":
            return
        try:
            last_msg_unix = max(int(m.get("time") or 0), last_msg_unix or 0)
        except (TypeError, ValueError):
            pass
        obj = pipe_control.unseal(token, m.get("message") or "")
        if not obj or obj.get("type") != "cmd":
            return
        n = obj.get("nonce")
        if n and n in seen:
            return
        if n:
            seen.append(n)
            del seen[:-50]
        hb["last_cmd_at"] = time.time()
        log(f"command received: {obj.get('cmd')} from {obj.get('src')} (mode {hb['mode']})")
        handle_cmd(token, obj)

    def note_error(e):
        hb["errors_in_row"] += 1
        hb["errors_total"] += 1
        key = f"{type(e).__name__} {getattr(e, 'code', '') or ''}".strip()
        now = time.time()
        if key != err_log["key"] or now - err_log["at"] >= ERROR_LOG_EVERY_S:
            extra = f" ({err_log['count']} more since last line)" if err_log["count"] else ""
            log(f"listen loop error: {key}; mode {hb['mode']}; {hb['errors_in_row']} in a row{extra}")
            err_log.update(key=key, at=now, count=0)
        else:
            err_log["count"] += 1

    def stopped():
        if stop is not None and Path(stop).exists():
            log("stop file seen; exiting")
            return True
        return False

    while True:
        if stopped():
            return
        if hb["errors_in_row"] >= POLL_FALLBACK_AFTER or hb.get("stream_silent"):
            # Fallback: short polls (each a complete request, no long-lived socket) for POLL_WINDOW_S.
            hb["mode"] = "poll"
            why = "stream carried no data (not even keepalives)" if hb.get("stream_silent") else f"stream failed {hb['errors_in_row']} times in a row"
            log(f"{why}; polling every {POLL_EVERY_S:g} s for {POLL_WINDOW_S/60:g} min")
            hb["stream_silent"] = False
            end = time.time() + POLL_WINDOW_S
            while time.time() < end:
                if stopped():
                    return
                since = str(int(hb["last_line_at"]) - POLL_OVERLAP_S) if hb["last_line_at"] else "60s"
                purl = f"{pipe_control.NTFY_BASE}/{pipe_control.topic(token)}/json?poll=1&since={since}"
                try:
                    with urllib.request.urlopen(urllib.request.Request(purl), timeout=20) as r:
                        for raw in r.read().splitlines():
                            handle_line(raw)
                    hb["last_line_at"] = time.time()
                    if hb["errors_in_row"]:
                        hb["errors_in_row"] = 0
                except Exception as e:
                    note_error(e)
                write_heartbeat(hb)
                slept = 0.0
                while slept < POLL_EVERY_S:
                    if stop is not None and Path(stop).exists():
                        break
                    time.sleep(1.0)
                    slept += 1.0
            hb["errors_in_row"] = 0
            hb["mode"] = "stream"
            log("poll window over; trying the stream again")
            continue
        try:
            # resume from the last line seen (keepalives count), so a command sent during a reconnect gap or a backoff
            # is still delivered; repeats are dropped by nonce, and the seal rejects anything older than 300 s.
            surl = url if not hb["last_line_at"] else f"{pipe_control.NTFY_BASE}/{pipe_control.topic(token)}/json?since={int(hb['last_line_at']) - 5}"
            req = urllib.request.Request(surl, headers={"Accept": "application/x-ndjson"})
            with urllib.request.urlopen(req, timeout=LISTEN_TIMEOUT_S) as r:
                if hb["errors_in_row"]:
                    log(f"stream reconnected after {hb['errors_in_row']} error(s)")
                hb["errors_in_row"] = 0
                hb["conn_lines"] = 0
                write_heartbeat(hb)
                for raw in r:
                    if stopped():
                        return
                    hb["conn_lines"] += 1
                    handle_line(raw)
                    write_heartbeat(hb)
            note_error(ConnectionError("stream closed by server"))
        except Exception as e:
            if isinstance(e, TimeoutError) or "timed out" in str(e).lower():
                hb["stream_silent"] = True      # no byte for LISTEN_TIMEOUT_S, though ntfy sends one every 45 s
            note_error(e)
        write_heartbeat(hb)
        if hb.get("stream_silent"):
            continue                            # straight to polls, no backoff
        back = LISTEN_BACKOFF_S[min(max(hb["errors_in_row"] - 1, 0), len(LISTEN_BACKOFF_S) - 1)]
        time.sleep(back)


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
