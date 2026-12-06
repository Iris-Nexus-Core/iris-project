#!/usr/bin/env python3
r"""Cortex duties for the PC helper (pipe_helper.py): ONE maintenance system for the browser capture page.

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

IrisCapture (added 2026-11-27, about 9 PM MST, call e478032b)
  The owned app iris-capture\ (IrisCapture 0.1.0, runs as <PC_USER>) is now the FIRST choice at call start; the Brave page
  is the fallback. The helper keeps the app process alive (idle in standby: devices stay closed without CALL_OPEN).
  Call start: mint a fresh page-scope ticket into iris-capture\ingest_ticket.txt (pc_host.py write-ticket, never
  printed), make sure the mic stream is on, and write iris-capture\CALL_OPEN; the app then opens the mic (-> 8790) and
  the speaker loopback (-> 8791, the speaker host). If the primary host is not linked GRACE_S later, the Brave page opens
  as before and the app's mic stream is switched off (speaker stream keeps running) so the two never fight for /ws.
  Call end: CALL_OPEN removed (devices close) plus the page CALL_END flag. The speaker host (pc_host.py run --port 8791,
  own state dir speaker\, primary secret, seal label "speaker") and its tunnel are kept alive here too.
  IRISCAPTURE_OFF beside this file turns the app path off (Brave page only, as before).
  IRISCAPTURE_PRIMARY (added 2026-11-27, ~9:10 PM, call 71ad9f5e test): IrisCapture stays the pipe;
  the helper will not open Brave and will not turn the app mic off. Remove the file to restore fallback.
  CORTEX_CMD: write a single word (start or call_end) to this file to drive call open/end without ntfy.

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
IC_DIR = BASE / "iris-capture"
IC_PYW = IC_DIR / ".venv" / "Scripts" / "pythonw.exe"
IC_CFG = IC_DIR / "iris_capture_config.json"
IC_OFF = HERE / "IRISCAPTURE_OFF"
PRIMARY = HERE / "IRISCAPTURE_PRIMARY"  # tonight's test: IrisCapture is the pipe; never open Brave, never turn app mic off
CMD_FILE = HERE / "CORTEX_CMD"          # non-ntfy start/call_end: write one word, helper consumes it
SPK_PORT = 8791
SPK_DIR = CORTEX / "speaker"
SPK_TUNNEL_LOG = SPK_DIR / "logs" / "tunnel.log"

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
    for name, needle in (("tunnel", f"localhost:{PORT}"), ("host", f"--port {PORT}"),
                         ("spk_tunnel", f"localhost:{SPK_PORT}"), ("spk_host", f"--port {SPK_PORT}"),
                         ("iriscapture", "iris_capture_app.py run")):
        if name.startswith("spk") or name == "iriscapture":
            if IC_OFF.exists() or not IC_DIR.exists():
                continue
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
        if name == "spk_tunnel":
            SPK_TUNNEL_LOG.parent.mkdir(parents=True, exist_ok=True)
            _spawn([str(CLOUDFLARED), "tunnel", "--no-autoupdate", "--logfile", str(SPK_TUNNEL_LOG), "--url", f"http://localhost:{SPK_PORT}"], CORTEX)
            time.sleep(8.0)
        elif name == "spk_host":
            env = dict(os.environ, IRIS_CORTEX_HOST_DIR=str(SPK_DIR), IRIS_CORTEX_SEAL_LABEL="speaker",
                       IRIS_AUDIO_CORTEX_SECRET=str(CORTEX / "secrets" / "host_secret.txt"))
            subprocess.Popen([str(PY), "-B", "pc_host.py", "run", "--port", str(SPK_PORT), "--tunnel-log", str(SPK_TUNNEL_LOG)],
                             cwd=str(CORTEX), env=env, close_fds=True, creationflags=NO_WINDOW,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif name == "iriscapture":
            start_iriscapture()
        elif name == "tunnel":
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


def start_iriscapture():
    _spawn([str(IC_PYW), "-B", str(IC_DIR / "iris_capture_app.py"), "run"], IC_DIR)


def stop_iriscapture():
    pids, _ = pids_like("iris_capture_app.py run")
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)


def set_mic(enabled):
    """Set mic_enabled in the app config; restart the app if it changed (config is read at app start). Returns changed."""
    try:
        cfg = json.loads(IC_CFG.read_text(encoding="utf-8-sig"))
    except Exception:
        return False
    if bool(cfg.get("mic_enabled", True)) == bool(enabled):
        return False
    cfg["mic_enabled"] = bool(enabled)
    tmp = IC_CFG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.replace(tmp, IC_CFG)
    stop_iriscapture()
    time.sleep(1.0)
    start_iriscapture()
    return True


def iriscapture_call_start():
    """Fresh ticket (never shown), mic on, CALL_OPEN. Returns True when the app path is usable."""
    if IC_OFF.exists() or not IC_DIR.exists():
        return False
    r = subprocess.run([str(PY), "-B", "pc_host.py", "write-ticket", "--out", str(IC_DIR / "ingest_ticket.txt"), "--ttl", "21600"],
                       cwd=str(CORTEX), timeout=30, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if r.returncode != 0:
        return False
    set_mic(True)
    (IC_DIR / "CALL_OPEN").write_text(str(int(time.time())))
    if not pids_like("iris_capture_app.py run")[0]:
        start_iriscapture()
    return True


def iriscapture_call_end():
    try:
        (IC_DIR / "CALL_OPEN").unlink()
    except OSError:
        pass


# ---------------------------------------------------------------- the duty loop
class Duties:
    def __init__(self):
        self.watch = new_watch()
        self.state = {}
        self.stop = False

    def on_cmd(self, cmd, now=None):
        now = time.time() if now is None else now
        if cmd == "start":
            fresh = not self.watch["call_open"]
            call_open(self.watch, now)
            if fresh:
                try:
                    self.watch["app_ok"] = iriscapture_call_start()
                except Exception as e:
                    self.watch["app_ok"] = False
                    log(f"IrisCapture call-start error: {type(e).__name__}")
            log(f"call start (sealed start from the box); IrisCapture={'armed' if self.watch.get('app_ok') else 'off'}; watching the link")
        elif cmd == "call_end":
            call_end(self.watch)
            iriscapture_call_end()
            try:      # the host tells the open page to release the mic and close its tab
                (CORTEX / "state").mkdir(parents=True, exist_ok=True)
                (CORTEX / "state" / "CALL_END").write_text(str(int(now)))
            except OSError:
                pass
            log("call end (sealed); page watch off; CALL_END flag set so the page closes itself")
        self._save()

    def tick(self, now=None, opener=None, services=None):
        now = time.time() if now is None else now
        self._poll_cmd_file()
        if OFF_FILE.exists():
            return {"off": True}
        svc = (services or ensure_services)(self.state, now)
        alive, linked = host_status()
        act = decide(self.watch, now, linked, alive, GUEST_FLAG.exists())
        if act == "launch":
            primary = PRIMARY.exists()
            if self.watch["attempts"] == 1 and self.watch.get("app_ok"):
                log("call start: IrisCapture path armed (ticket not shown)"
                    + ("; IRISCAPTURE_PRIMARY: Brave fallback off" if primary
                       else f"; Brave page only if not linked in {int(GRACE_S)} s"))
            elif primary:
                log(f"page fallback skipped (IRISCAPTURE_PRIMARY); IrisCapture mic stays on (attempt {self.watch['attempts']})")
            else:
                if opener is None and self.watch.get("app_ok"):
                    try:
                        if set_mic(False):
                            log("IrisCapture mic did not link; mic stream off (speaker stays), falling back to the page")
                    except Exception as e:
                        log(f"mic-off error: {type(e).__name__}")
                ok = (opener or open_page)()
                log(f"page launch attempt {self.watch['attempts']}: {'ok' if ok else 'FAILED'} (pass not shown)")
        self._save()
        return {"services": svc, "linked": linked, "host_alive": alive, "action": act, "attempts": self.watch["attempts"]}

    def _poll_cmd_file(self):
        """Non-ntfy trigger: a one-word file CORTEX_CMD (start or call_end) written beside the helper."""
        try:
            if not CMD_FILE.exists():
                return
            raw = CMD_FILE.read_text(encoding="utf-8", errors="replace").strip().split()[:1]
            try:
                CMD_FILE.unlink()
            except OSError:
                return
            if raw and raw[0].lower() in ("start", "call_end"):
                self.on_cmd(raw[0].lower())
                log(f"local CORTEX_CMD {raw[0].lower()}")
        except Exception as e:
            log(f"CORTEX_CMD error: {type(e).__name__}")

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
