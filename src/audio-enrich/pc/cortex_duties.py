#!/usr/bin/env python3
"""Cortex duties for the PC helper (pipe_helper.py): ONE maintenance system for the browser capture page.

Built 2026-11-27, about 7:10 PM MST (America/Phoenix), at Drayden's direction on voice call 7af6abd8. Replaces the old
audio_features_pc.py sender supervision. Stdlib only. Runs as the logged-in user (interactive, Limited) so the browser
opens on his desktop in his own Brave profile.

What it does
  1. Keeps the capture host (pc_host.py, 127.0.0.1:8790) and its quick tunnel (cloudflared -> 8790) alive.
  2. Call start: the box watchdog sends the sealed "start" command on the rising edge of a live call (same sealed ntfy
     channel the helper already listens on; works with no old pipe). The helper then opens the capture page in the
     default browser with a fresh pass: `pc_host.py open-page`, which launches the default browser's exe directly so the
     #t fragment survives. The pass is never printed or logged.
  3. Page link: the host's state/host_status.json says whether a page is connected (client_connected). While a call is
     open and the page is NOT linked for GRACE_S, relaunch once, then back off (20, 40, 80, 160, 300 s), at most
     MAX_ATTEMPTS per call. A page that is linked resets the counter. No relaunch while linked, so no duplicate tabs.
  4. Call end: the box sends sealed "call_end" (falling edge). The helper stops watching; a closed tab is then left closed.
     Failsafe: the watch also ends CALL_MAX_S (3 h) after the last start command.
  5. GUEST_HERE (file in this folder) pauses page launching. It never touches audio itself.

Stop it: create HELPER_STOP beside pipe_helper.py (the helper exits), or CORTEX_DUTIES_OFF (only these duties stop).
The old sender (audio_features_pc.py) is retired: the helper no longer restarts it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent                                   # C:\Users\<PC_USER>\GrokBot-CallCapture
CORTEX = BASE / "audio-cortex-host"
CLOUDFLARED = BASE / "audio-pipe" / "cloudflared.exe"
PY = HERE / ".venv" / "Scripts" / "python.exe"
PORT = 8790
HOST_STATUS = CORTEX / "state" / "host_status.json"
TUNNEL_LOG = CORTEX / "logs" / "tunnel.log"
LOG = CORTEX / "logs" / "helper_cortex.log"
OFF_FILE = HERE / "CORTEX_DUTIES_OFF"
GUEST_FLAG = HERE / "GUEST_HERE"
STATE_FILE = CORTEX / "state" / "call_watch.json"

GRACE_S = 20.0            # page unlinked this long during a call before we relaunch (an open tab reconnects on its own)
BACKOFF_S = (0.0, 20.0, 40.0, 80.0, 160.0, 300.0)
MAX_ATTEMPTS = 6
CALL_MAX_S = 3 * 3600.0
STATUS_FRESH_S = 6.0
SPAWN_COOLDOWN_S = 30.0
NO_WINDOW = 0x08000000    # CREATE_NO_WINDOW


def log(msg):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | {msg}\n")
    except OSError:
        pass


# ---------------------------------------------------------------- pure decision logic (unit tested)
def new_watch():
    return {"call_open": False, "opened_at": None, "attempts": 0, "unlinked_since": None, "last_launch": None}


def decide(w, now, linked, host_alive, guest):
    """Return 'launch' or None, and update w. Pure: no I/O."""
    if not w["call_open"]:
        return None
    if now - (w["opened_at"] or now) > CALL_MAX_S:
        w["call_open"] = False
        return None
    if linked:
        w["attempts"] = 0
        w["unlinked_since"] = None
        return None
    if not host_alive or guest:
        w["unlinked_since"] = None      # cannot link anyway; the host duty / Guest's flag owns this
        return None
    if w["unlinked_since"] is None:
        w["unlinked_since"] = now
    first = w["attempts"] == 0
    if not first and now - w["unlinked_since"] < GRACE_S:
        return None
    if w["attempts"] >= MAX_ATTEMPTS:
        return None
    wait = BACKOFF_S[min(w["attempts"], len(BACKOFF_S) - 1)]
    if w["last_launch"] is not None and now - w["last_launch"] < wait:
        return None
    # first attempt of a call: launch immediately when the page is not linked (call-start); later ones respect grace/backoff
    w["attempts"] += 1
    w["last_launch"] = now
    return "launch"


def call_open(w, now):
    """Sealed 'start' from the box. Idempotent: a repeat inside an open call does not reset the attempt counter."""
    if not w["call_open"]:
        w.update(new_watch())
        w["call_open"] = True
    w["opened_at"] = now


def call_end(w):
    w.update(new_watch())


# ---------------------------------------------------------------- Windows helpers
def _ps(cmd, timeout=15):
    return subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], stderr=subprocess.DEVNULL,
                                   text=True, timeout=timeout, creationflags=NO_WINDOW if os.name == "nt" else 0)


def pids_like(needle):
    """Process ids whose command line contains needle (WMI LIKE filter). Returns (pids, ok)."""
    try:
        out = _ps("Get-CimInstance -ClassName Win32_Process -Filter \"CommandLine LIKE '%%%s%%' AND NOT CommandLine LIKE '%%Get-CimInstance%%'\" | Select-Object -ExpandProperty ProcessId" % needle)
        return [int(x) for x in out.split() if x.isdigit()], True
    except Exception:
        return [], False


def host_status():
    """(alive, linked) from the host's own status file."""
    try:
        d = json.loads(HOST_STATUS.read_text(encoding="utf-8"))
        age = time.time() - float(d.get("t") or 0)
        return age < STATUS_FRESH_S, bool(d.get("client_connected"))
    except Exception:
        return False, False


def _spawn(args, cwd):
    return subprocess.Popen(args, cwd=str(cwd), close_fds=True, creationflags=NO_WINDOW,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ensure_services(state, now):
    """Host and tunnel stay up. Cheap path first: a fresh host_status.json means the host is alive (no process listing).
    Process listings (powershell) run at most every 60 s, and each service is started only on a positive 'missing'
    answer, with a 30 s cooldown. (8:2x PM: the old 5 s double listing was itself burning CPU on a loaded PC.)"""
    out = {}
    alive, _ = host_status()
    if alive and now - state.get("tunnel_checked", 0) < 60:
        return {"host": "alive", "tunnel": "recently checked"}
    state["tunnel_checked"] = now
    for name, needle in (("tunnel", f"localhost:{PORT}"), ("host", "pc_host.py run")):
        if name == "host" and alive:
            out[name] = "alive"
            continue
        pids, ok = pids_like(needle)
        if not ok:
            out[name] = "query_failed"
            continue
        if pids:
            out[name] = "running"
            continue
        if now - state.get(f"spawn_{name}", 0) < SPAWN_COOLDOWN_S:
            out[name] = "cooldown"
            continue
        state[f"spawn_{name}"] = now
        if name == "tunnel":
            TUNNEL_LOG.parent.mkdir(parents=True, exist_ok=True)
            _spawn([str(CLOUDFLARED), "tunnel", "--no-autoupdate", "--logfile", str(TUNNEL_LOG), "--url", f"http://localhost:{PORT}"], CORTEX)
            time.sleep(8.0)      # let it register and write its URL before the host reads the log
        else:
            _spawn([str(PY), "-B", "pc_host.py", "run", "--port", str(PORT), "--tunnel-log", str(TUNNEL_LOG)], CORTEX)
        log(f"{name} was not running; started it")
        out[name] = "started"
    return out


def open_page():
    """pc_host.py open-page: mints a fresh pass and launches the default browser exe with it. Output is discarded."""
    r = subprocess.run([str(PY), "-B", "pc_host.py", "open-page", "--port", str(PORT)], cwd=str(CORTEX), timeout=30,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    return r.returncode == 0


# ---------------------------------------------------------------- the duty loop
class Duties:
    def __init__(self):
        self.watch = new_watch()
        self.state = {}
        self.stop = False

    def on_cmd(self, cmd, now=None):
        now = time.time() if now is None else now
        if cmd == "start":
            call_open(self.watch, now)
            log("call start (sealed start from the box); watching the page link")
        elif cmd == "call_end":
            call_end(self.watch)
            try:      # the host tells the open page to release the mic and close its tab
                (CORTEX / "state").mkdir(parents=True, exist_ok=True)
                (CORTEX / "state" / "CALL_END").write_text(str(int(now)))
            except OSError:
                pass
            log("call end (sealed); page watch off; CALL_END flag set so the page closes itself")
        self._save()

    def tick(self, now=None, opener=None, services=None):
        now = time.time() if now is None else now
        if OFF_FILE.exists():
            return {"off": True}
        svc = (services or ensure_services)(self.state, now)
        alive, linked = host_status()
        act = decide(self.watch, now, linked, alive, GUEST_FLAG.exists())
        if act == "launch":
            ok = (opener or open_page)()
            log(f"page launch attempt {self.watch['attempts']}: {'ok' if ok else 'FAILED'} (pass not shown)")
        self._save()
        return {"services": svc, "linked": linked, "host_alive": alive, "action": act, "attempts": self.watch["attempts"]}

    def _save(self):
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(json.dumps({k: self.watch[k] for k in self.watch}), encoding="utf-8")
        except OSError:
            pass

    def loop(self, stop_file=None):
        log("cortex duties on: keep host+tunnel alive, open the page at call start, relaunch if the link drops during a call")
        while not self.stop:
            if stop_file is not None and Path(stop_file).exists():
                return
            try:
                self.tick()
            except Exception as e:
                log(f"duty error: {type(e).__name__}: {e}")
            time.sleep(5.0)


if __name__ == "__main__":
    d = Duties()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        print(json.dumps({"host_status": host_status(), "tunnel": pids_like(f"localhost:{PORT}")[0], "host": pids_like("pc_host.py run")[0]}))
    elif cmd == "open":
        print("ok" if open_page() else "failed")
