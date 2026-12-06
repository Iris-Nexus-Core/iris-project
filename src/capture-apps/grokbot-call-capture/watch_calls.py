#!/usr/bin/env python3
"""Watch for a voice call on this PC and start (or stop) the capture tool.

This does not change IrisCall or Grok Bot. It only looks at the same
Windows microphone-in-use record that the system already keeps for
privacy, and at whether that app is running.

When any application (Grok Bot, Zoom, Teams, a browser, and others)
starts using the microphone, this launches capture_call.py if it is not
already running, so every call session is captured by default with no
opt-in. This tool, IrisCall, and a few Windows system apps are ignored
so the capture's own microphone use does not keep a session open.
When the microphone is released for a few seconds, it stops that
capture so the next call gets a new log file, in the same logs and
audio folders.

The watcher itself is meant to run in the background and to start when
you sign in to Windows. Create a file named WATCH_STOP in this folder
to exit the watcher without touching a capture that is already running.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from ctypes import wintypes, byref
import ctypes
from datetime import datetime, timedelta, timezone
from pathlib import Path

import call_detect

APP_DIR = Path(__file__).resolve().parent
CAPTURE = APP_DIR / "capture_call.py"
STATUS_PATH = APP_DIR / "watch_status.log"
PID_PATH = APP_DIR / "watch.pid"
CAPTURE_PID_PATH = APP_DIR / "capture.pid"
STOP_CAPTURE = APP_DIR / "STOP"
STOP_WATCH = APP_DIR / "WATCH_STOP"
VENV_PYTHON = Path(r"C:\Users\<PC_USER>\IrisCall-Windows\.venv\Scripts\python.exe")
VENV_PYTHONW = Path(r"C:\Users\<PC_USER>\IrisCall-Windows\.venv\Scripts\pythonw.exe")
POLL_SECONDS = 2.0
END_GRACE_SECONDS = 12.0
kernel32 = ctypes.windll.kernel32
STILL_ACTIVE = 259
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200

try:
    from zoneinfo import ZoneInfo
    PHOENIX = ZoneInfo("America/Phoenix")
except Exception:
    PHOENIX = timezone(timedelta(hours=-7), "MST")


def now():
    return datetime.now(PHOENIX)


def stamp(dt=None):
    dt = dt or now()
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{dt:%Y-%m-%d} {hour}:{dt:%M:%S} {ampm} {dt.tzname() or 'MST'}"


def status(msg):
    line = f"{stamp()}  {msg}"
    try:
        with open(STATUS_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
    except OSError:
        pass
    try:
        # pythonw has no console; this is harmless then
        print(line, flush=True)
    except OSError:
        pass




def process_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(h, byref(code)) and code.value == STILL_ACTIVE:
            return True
        return False
    finally:
        kernel32.CloseHandle(h)


def call_is_active():
    return call_detect.call_is_active()


def active_description():
    return call_detect.describe_active()




def capture_pid():
    if not CAPTURE_PID_PATH.exists():
        return None
    try:
        pid = int(CAPTURE_PID_PATH.read_text(encoding="utf-8").strip())
    except Exception:
        return None
    if process_alive(pid):
        return pid
    return None


def start_capture():
    if capture_pid():
        return capture_pid()
    if STOP_CAPTURE.exists():
        try:
            STOP_CAPTURE.unlink()
        except OSError:
            pass
    py = VENV_PYTHON if VENV_PYTHON.exists() else Path(sys.executable)
    logp = APP_DIR / "capture_run.log"
    logf = open(logp, "a", encoding="utf-8")
    creation = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    cmd = [str(py), str(CAPTURE)]
    app = call_detect.primary_call_app()
    if app and app.get("exe"):
        cmd.extend(["--target", app["exe"]])
        status(f"Starting capture for {app['friendly']}")
    try:
        import call_context
        hw_path, _hw_text = call_context.write_hot_window()
        status(f"Hot window written to {hw_path}")
    except Exception as e:
        status(f"Hot window failed (starting capture anyway): {e}")
    proc = subprocess.Popen(
        cmd,
        cwd=str(APP_DIR),
        stdout=logf,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        creationflags=creation,
        close_fds=True,
    )
    status(f"Started capture (launcher pid {proc.pid})")
    # capture_call.py writes its own PID file after it starts
    for _ in range(40):
        time.sleep(0.25)
        pid = capture_pid()
        if pid:
            return pid
    status("Capture launched but PID file not seen yet")
    return proc.pid


def stop_capture():
    pid = capture_pid()
    if not pid:
        return
    try:
        STOP_CAPTURE.write_text("stop\n", encoding="utf-8")
        status(f"Asked capture PID {pid} to stop (call ended)")
    except OSError as e:
        status(f"Could not write STOP file: {e}")
        return
    for _ in range(40):
        time.sleep(0.25)
        if not process_alive(pid):
            status("Capture stopped")
            return
    status(f"Capture PID {pid} still running after STOP; leaving it")


def already_watching():
    if not PID_PATH.exists():
        return None
    try:
        pid = int(PID_PATH.read_text(encoding="utf-8").strip())
    except Exception:
        return None
    if pid == os.getpid():
        return None
    if process_alive(pid):
        return pid
    return None


def write_pid():
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")


def clear_pid():
    try:
        if PID_PATH.exists():
            text = PID_PATH.read_text(encoding="utf-8").strip()
            if text == str(os.getpid()):
                PID_PATH.unlink()
    except OSError:
        pass


def run():
    existing = already_watching()
    if existing:
        status(f"Watcher already running as PID {existing}; exiting")
        return 0
    if STOP_WATCH.exists():
        try:
            STOP_WATCH.unlink()
        except OSError:
            pass
    write_pid()
    status("Watcher started; will launch capture when any call begins")
    idle_since = None
    last_active = None
    try:
        while not STOP_WATCH.exists():
            try:
                active = call_is_active()
            except Exception as e:
                status(f"Call-state check failed: {e}")
                active = False
            running = capture_pid()
            if active:
                idle_since = None
                if last_active is not True:
                    status("Call detected: " + active_description())
                    last_active = True
                if not running:
                    start_capture()
            else:
                if last_active is not False:
                    if last_active is True:
                        status("The call app is no longer using the microphone; waiting a moment before stopping capture")
                    last_active = False
                if running:
                    if idle_since is None:
                        idle_since = time.time()
                    elif time.time() - idle_since >= END_GRACE_SECONDS:
                        stop_capture()
                        idle_since = None
                else:
                    idle_since = None
            time.sleep(POLL_SECONDS)
        status("WATCH_STOP seen; watcher exiting (capture left as it is)")
    except Exception as e:
        status(f"Watcher error: {e}")
        import traceback
        status(traceback.format_exc())
        return 1
    finally:
        clear_pid()
        if STOP_WATCH.exists():
            try:
                STOP_WATCH.unlink()
            except OSError:
                pass
        status("Watcher stopped")
    return 0


def main():
    APP_DIR.mkdir(parents=True, exist_ok=True)
    return run()


if __name__ == "__main__":
    sys.exit(main())
