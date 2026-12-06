#!/usr/bin/env python3
"""STAGED ONLY (not deployed). PC-side runner for the stall rule.

Runs as its own process next to watch_calls.py. It never starts, stops,
restarts or signals IrisCall, capture_call.py or watch_calls.py, and it
writes nothing into their files. It only READS:
  - <APP>\\logs\\<stem>.holds.jsonl and <stem>.turns.jsonl (the newest call)
  - <APP>\\capture.pid (to know whether a capture is running)
and WRITES only inside its own folder <APP>\\stall-rule\\:
  - stall_events.jsonl        (PC copy of the stall ledger)
  - <stem>.stalls.jsonl       (stall event file per call)
  - stall_status.log          (one plain status line per stall)
Optional --toast shows a silent Windows notification with the status
line (audio silent="true"; nothing is played aloud). Off by default.

Exit: create <APP>\\stall-rule\\STALL_STOP.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True   # never drop .pyc files in the capture folder
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stall_rule as sr  # noqa: E402
import scaffold_toggle  # noqa: E402

APP = Path(os.environ.get("GROKBOT_CAPTURE_DIR", r"C:\Users\<PC_USER>\GrokBot-CallCapture"))
LOGS = APP / "logs"
OUT = APP / "stall-rule"
CAPTURE_PID = APP / "capture.pid"


def capture_running() -> bool:
    try:
        pid = int(CAPTURE_PID.read_text().strip().split()[0])
    except Exception:
        return False
    try:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def newest_holds(max_age_s: float = 120.0) -> Path | None:
    files = sorted(LOGS.glob("call-*.holds.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if files and time.time() - files[0].stat().st_mtime <= max_age_s:
        return files[0]
    return None


def toast(text: str) -> None:
    xml = ("<toast><visual><binding template='ToastGeneric'><text>Iris</text><text>"
           + text.replace("&", "&amp;").replace("<", "&lt;").replace("'", "&apos;")
           + "</text></binding></visual><audio silent='true'/></toast>")
    ps = ("[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
          "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom,ContentType=WindowsRuntime]|Out-Null;"
          f"$x=New-Object Windows.Data.Xml.Dom.XmlDocument;$x.LoadXml(\"{xml}\");"
          "$t=[Windows.UI.Notifications.ToastNotification]::new($x);"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('IrisStallRule').Show($t)")
    subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                     creationflags=0x08000000)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--toast", action="store_true", help="silent desktop notification (off by default)")
    ap.add_argument("--poll", type=float, default=1.0)
    a = ap.parse_args()
    if not scaffold_toggle.enabled():
        print(scaffold_toggle.DISABLED_MESSAGE + "; stall watcher not started")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    os.environ["STALL_LEDGER"] = str(OUT / "stall_events.jsonl")
    stop_file = OUT / "STALL_STOP"
    done: set[str] = set()
    while not stop_file.exists():
        h = newest_holds() if capture_running() else None
        if h is None or h.name in done:
            time.sleep(5)
            continue
        stem = sr.call_id_for(h)
        sr.watch(h, None, None, None, OUT / f"{stem}.stalls.jsonl", OUT / "stall_status.log", a.poll,
                 stop=lambda: stop_file.exists() or not capture_running(),
                 notify=toast if a.toast else None)
        done.add(h.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
