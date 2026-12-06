#!/usr/bin/env python3
"""Start Iris box daemons that should stay up, and leave alone anything deliberately stopped.

Stdlib only, no model, no network, no audio pull or recognizer. Safe to run often: each start
path is idempotent, stop/off files are never removed here, and a throttle keeps hooks quiet.

Targets: voice_monitor, epicenter_daemon, rolling_follower, call_start_watcher, beats_from_fan, audio_supervisor (2026-11-27), epicenter_standard_watch, shadow_watch (2026-11-28), voice_shadow_pipeline (2026-11-28 3:18 PM MST), qwen_closeout_shadow (2026-11-28 9:16 PM MST, call 77659293).
Hosts (call this, are not started by it): thinking_box, pipe_watchdog, ~/.bashrc / login.

Usage:
  ensure_daemons.py ensure   # check and start anything missing (bashrc, manual, tests)
  ensure_daemons.py once     # same, but skip if a check ran in the last 30 s (loop hooks)
  ensure_daemons.py status

voice_shadow_pipeline stale guard (2026-11-28, call 5221603d): if that pid is alive but
health.json at_unix is older than SHADOW_STALE_S (default 180 s; the watcher writes health
every 0.5 s live / 2 s idle), raise a RED alert in alerts/ (same JSON shape and alerts.log
line as an audio-pipe drop, but named shadow_pipeline_stale_* so it does not trip the
audio-pipe routine or the llama audio_guard), then TERM/KILL the frozen pid and restart
it through the existing start function. WATCHER_STOP still means do nothing. A 5-minute
cooldown and a cap of 3 restarts per hour stop a restart storm; the cap raises a flag and
stops restarting. A fresh health file resolves the flag. No per-turn time limit or memory cap.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = next((d for d in HERE.parents if (d / "paths.py").is_file() and (d / "ai-memory").is_dir()), Path("/workspace/iris"))
STATE = Path(os.environ.get("BOX_KEEPALIVE_STATE", HERE / "state"))
LOGS = Path(os.environ.get("BOX_KEEPALIVE_LOGS", HERE / "logs"))
THROTTLE_S = float(os.environ.get("BOX_KEEPALIVE_THROTTLE_S", "30"))


def paths():
    iris = Path(os.environ.get("BOX_KEEPALIVE_IRIS", ROOT))
    vm = Path(os.environ.get("BOX_KEEPALIVE_VOICE_MONITOR", "/workspace/voice-monitor"))
    enrich = iris / "jobs" / "audio-enrich"
    return {
        "iris": iris,
        "voice_monitor": vm,
        "epicenter": iris / "jobs" / "epicenter-daemon",
        "rolling_follower": iris / "jobs" / "rolling-follower",
        "watcher": iris / "jobs" / "call-start-watcher",
        "enrich": enrich,
        "memory_map": iris / "research" / "memory_map_test",
    }


def stop_files_for(p):
    enrich = p["enrich"]
    guest = [
        enrich / "GUEST_HERE",
        enrich / "state" / "GUEST_HERE",
        enrich / "pc" / "GUEST_HERE",
        Path("/workspace/iris/jobs/audio-features/GUEST_HERE"),
        Path("/dev/shm/iris-audio/GUEST_HERE"),
    ]
    helper = [
        enrich / "HELPER_STOP",
        enrich / "state" / "HELPER_STOP",
        enrich / "pc" / "HELPER_STOP",
        enrich / "CORTEX_DUTIES_OFF",
        enrich / "state" / "CORTEX_DUTIES_OFF",
        enrich / "pc" / "CORTEX_DUTIES_OFF",
    ]
    return {
        "voice_monitor": [p["voice_monitor"] / "MONITOR_STOP"],
        "epicenter_daemon": [p["epicenter"] / "state" / "DAEMON_STOP"],
        "rolling_follower": [p["rolling_follower"] / "state" / "DAEMON_STOP"],
        "call_start_watcher": [p["watcher"] / "STOP"],
        "beats_from_fan": [enrich / "state" / "BEATS_STOP", *guest, *helper],
        "epicenter_standard_watch": [
            p["memory_map"] / "shadow" / "epicenter_standard" / "STOP"
        ],
        "shadow_watch": [p["memory_map"] / "shadow" / "WATCHER_STOP"],
        "voice_shadow_pipeline": [p["iris"] / "jobs" / "voice-ownership" / "logs" / "shadow_pipeline" / "WATCHER_STOP"],
        "qwen_closeout_shadow": [p["iris"] / "jobs" / "voice-ownership" / "context_cortex" / "shadow_logs" / "qwen_closeout" / "QWEN_SHADOW_STOP"],
        "launch_listener": [p["iris"] / "jobs" / "voice-ownership" / "launcher" / "LISTENER_STOP"],
    }


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def read_pid(pidf):
    try:
        pid = int(Path(pidf).read_text().strip().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return pid if pid_alive(pid) else None


def running(spec):
    for f in spec["pid_files"]:
        pid = read_pid(f)
        if pid:
            return pid
    needle = spec.get("cmdline")
    if not needle:
        return None
    try:
        out = subprocess.check_output(["ps", "-eo", "pid,args"], text=True, stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001
        return None
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and needle in parts[1] and "ensure_daemons" not in parts[1]:
            try:
                return int(parts[0])
            except ValueError:
                continue
    return None


def first_existing(files):
    for f in files:
        if Path(f).exists():
            return Path(f)
    return None


def log(msg):
    LOGS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %I:%M:%S %p MST", time.localtime()).replace(" 0", " ")
    if stamp.startswith("0"):
        stamp = stamp[1:]
    # 12-hour with lstrip already handled roughly; keep a plain ISO-like plus MST
    from datetime import datetime
    from zoneinfo import ZoneInfo
    stamp = datetime.now(ZoneInfo("America/Phoenix")).strftime("%Y-%m-%d %I:%M:%S %p MST").replace(" 0", " ")
    line = f"{stamp} {msg}\n"
    with open(LOGS / "ensure.log", "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
    return line


def start_voice_monitor(p):
    return subprocess.run(
        [sys.executable, str(p["voice_monitor"] / "voice_monitor.py"), "start"],
        cwd=str(p["voice_monitor"]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20,
    )


def start_epicenter(p):
    return subprocess.run(
        [sys.executable, "-B", str(p["epicenter"] / "epicenter_daemon.py"), "start"],
        cwd=str(p["epicenter"]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20,
    )

def start_rolling_follower(p):
    return subprocess.run(
        [sys.executable, "-B", str(p["rolling_follower"] / "rolling_follower.py"), "start"],
        cwd=str(p["rolling_follower"]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20,
    )



def start_watcher(p):
    # start.sh unlinks STOP; the caller must already have refused if STOP exists.
    return subprocess.run(
        ["bash", str(p["watcher"] / "start.sh")],
        cwd=str(p["watcher"]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20,
    )


def start_beats(p):
    """Start beats without touching BEATS_STOP (the official start script removes it)."""
    enrich = p["enrich"]
    state, logs = enrich / "state", enrich / "logs"
    state.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    stop, pidf, logf = state / "BEATS_STOP", state / "beats_from_fan.pid", logs / "beats_from_fan.log"
    # 2026-11-28 (Drayden 10:39 AM): the interpreter lives in the non-dot folder venv-keep (a box refresh wipes dot-named
    # caches such as .venv). NEVER fall back to the system python: refuse, and let the audio supervisor's venv_guard
    # rebuild it from the pinned requirements and raise the alert.
    py = enrich / "venv-keep" / "bin" / "python"
    chk = None
    if py.is_file():
        try:
            chk = subprocess.run([str(py), "-B", "-c", "import numpy"], capture_output=True, timeout=30).returncode
        except (OSError, subprocess.TimeoutExpired):
            chk = 1
    if chk != 0:
        class Refused:
            returncode = 1
            stdout = f"refused: {py} missing or cannot import numpy; audio supervisor venv_guard rebuilds it (no system-python fallback)"
        return Refused
    out = open(logf, "a", encoding="utf-8")
    proc = subprocess.Popen(
        [str(py), "-B", str(enrich / "beats_from_fan.py"), "run", "--stop-file", str(stop)],
        cwd=str(enrich), stdout=out, stderr=subprocess.STDOUT, start_new_session=True, stdin=subprocess.DEVNULL,
    )
    time.sleep(0.8)
    pidf.write_text(str(proc.pid) + "\n")
    class R:
        returncode = 0 if pid_alive(proc.pid) else 1
        stdout = f"started pid {proc.pid}" if pid_alive(proc.pid) else "failed to stay up"
    return R()


def start_audio_supervisor(p):
    """Audio supervisor (2026-11-27, call 488d4e67). Its start script never removes its stop file."""
    return subprocess.run(
        ["bash", str(p["iris"] / "jobs" / "audio-supervisor" / "start_audio_supervisor.sh")],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20,
    )


def _mm(p):
    return p.get("memory_map") or (p["iris"] / "research" / "memory_map_test")


def check_memory_map_venv(p):
    """Return (ok, detail). Require the dedicated venv and a working torch import. Never fall back to system python."""
    py = _mm(p) / "venv" / "bin" / "python"
    if not py.is_file():
        return False, (
            f"memory-map venv interpreter missing: {py}. "
            "The shadow watchers will not be started. Recreate it with: "
            f"python3 -m venv {_mm(p) / 'venv'} && {py} -m pip install -r {_mm(p) / 'requirements-venv.txt'} "
            "--extra-index-url https://download.pytorch.org/whl/cpu"
        )
    try:
        r = subprocess.run(
            [str(py), "-B", "-c", "import torch"],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"memory-map venv at {py} could not be executed to import torch ({type(e).__name__})"
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip().replace("\n", " ")[:240]
        return False, f"memory-map venv at {py} cannot import torch: {err or ('rc ' + str(r.returncode))}"
    return True, "ok"


def alert_memory_map_venv(p, detail):
    """Log a clear alert and write a sticky notice. Do not start the watchers. Do not use audio alerts/active."""
    msg = f"ALERT: memory-map shadow venv is not usable; refusing to start shadow watchers. {detail}"
    notice = _mm(p) / "shadow" / "VENV_ALERT.txt"
    already = False
    try:
        already = notice.is_file() and detail in notice.read_text(encoding="utf-8")
    except OSError:
        already = False
    if not already:
        log(f"source={os.environ.get('BOX_KEEPALIVE_SOURCE', 'ensure')} memory_map_venv {msg}")
        try:
            notice.parent.mkdir(parents=True, exist_ok=True)
            from datetime import datetime
            from zoneinfo import ZoneInfo
            stamp = datetime.now(ZoneInfo("America/Phoenix")).strftime("%Y-%m-%d %I:%M:%S %p MST").replace(" 0", " ")
            notice.write_text(f"{stamp}\n{msg}\n", encoding="utf-8")
        except OSError:
            pass
    class Refused:
        returncode = 1
        stdout = f"refused: {detail}"
    return Refused()


def clear_memory_map_venv_alert(p):
    notice = _mm(p) / "shadow" / "VENV_ALERT.txt"
    try:
        if notice.exists():
            notice.unlink()
    except OSError:
        pass


def _start_memory_map_script(p, script_name, log_path):
    """Launch one shadow watcher with nice 10. Never unlinks a stop file."""
    ok, detail = check_memory_map_venv(p)
    if not ok:
        return alert_memory_map_venv(p, detail)
    clear_memory_map_venv_alert(p)
    mm = _mm(p)
    py = mm / "venv" / "bin" / "python"
    script = mm / "run6" / "scripts" / script_name
    log_path.parent.mkdir(parents=True, exist_ok=True)
    out = open(log_path, "a", encoding="utf-8")
    proc = subprocess.Popen(
        ["nice", "-n", "10", str(py), "-u", str(script)],
        cwd=str(script.parent), stdout=out, stderr=subprocess.STDOUT,
        start_new_session=True, stdin=subprocess.DEVNULL,
    )
    time.sleep(0.8)
    class R:
        returncode = 0 if pid_alive(proc.pid) else 1
        stdout = f"started pid {proc.pid}" if pid_alive(proc.pid) else "failed to stay up"
    return R()


def start_epicenter_standard_watch(p):
    """Parallel epicenter -> standard+deductive shadow test. Official start is nice -n 10; STOP is never removed here."""
    return _start_memory_map_script(
        p, "epicenter_standard_watch.py",
        _mm(p) / "shadow" / "epicenter_standard" / "watch.log",
    )


def start_shadow_watch(p):
    """Transcript-tail shadow watcher (queries.jsonl). Resumes saved offsets; no historical backfill. WATCHER_STOP is never removed here."""
    return _start_memory_map_script(
        p, "shadow_watch.py",
        _mm(p) / "shadow" / "watcher.log",
    )


def start_voice_shadow_pipeline(p):
    """Voice-ownership shadow pipeline (2026-11-28, call bc8fb9dd): shadow packets only, never sent anywhere."""
    d = p["iris"] / "jobs" / "voice-ownership"
    return subprocess.run(
        [sys.executable, "-B", str(d / "shadow_pipeline" / "shadow_watcher.py"), "start"],
        cwd=str(d), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20,
    )


def start_qwen_closeout_shadow(p):
    """Qwen3-4B close-out shadow test (2026-11-28, call 77659293). Watches close-outs,
    runs Qwen beside the code packet, never changes the live path. QWEN_SHADOW_STOP
    is never removed here."""
    d = p["iris"] / "jobs" / "voice-ownership" / "context_cortex"
    return subprocess.run(
        [sys.executable, "-B", str(d / "qwen_closeout_shadow.py"), "start"],
        cwd=str(d), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=20,
    )


def start_launch_listener(p):
    """Box launch listener for the PC call shortcut (2026-12-01, callctl build). LISTENER_STOP is never removed here."""
    d = p["iris"] / "jobs" / "voice-ownership" / "launcher"
    (d / "logs").mkdir(exist_ok=True)
    proc = subprocess.Popen([sys.executable, "-B", str(d / "box_launch_listener.py"), "run"], cwd=str(d),
                            stdout=open(d / "logs" / "launch_listener.out", "a"), stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    time.sleep(1.0)
    class R:
        returncode = 0 if pid_alive(proc.pid) else 1
        stdout = f"started pid {proc.pid}"
    return R()


def specs(p=None):
    p = p or paths()
    stops = stop_files_for(p)
    return [
        {"name": "voice_monitor", "pid_files": [p["voice_monitor"] / "monitor.pid"],
         "cmdline": "voice_monitor.py run", "stop_files": stops["voice_monitor"],
         "start": lambda: start_voice_monitor(p)},
        {"name": "epicenter_daemon", "pid_files": [p["epicenter"] / "state" / "daemon.pid"],
         "cmdline": "epicenter_daemon.py run", "stop_files": stops["epicenter_daemon"],
         "start": lambda: start_epicenter(p)},
        {"name": "rolling_follower", "pid_files": [p["rolling_follower"] / "state" / "daemon.pid"],
         "cmdline": "rolling_follower.py run", "stop_files": stops["rolling_follower"],
         "start": lambda: start_rolling_follower(p)},
        {"name": "call_start_watcher", "pid_files": [p["watcher"] / "run" / "watcher.pid"],
         "cmdline": "call_start_watcher.py run", "stop_files": stops["call_start_watcher"],
         "start": lambda: start_watcher(p)},
        {"name": "beats_from_fan", "pid_files": [p["enrich"] / "state" / "beats_from_fan.pid"],
         "cmdline": "beats_from_fan.py run", "stop_files": stops["beats_from_fan"],
         "start": lambda: start_beats(p)},
        {"name": "audio_supervisor", "pid_files": [p["iris"] / "jobs" / "audio-supervisor" / "state" / "supervisor.pid"],
         "cmdline": "audio_supervisor.py run",
         "stop_files": [p["iris"] / "jobs" / "audio-supervisor" / "state" / "SUPERVISOR_STOP"],
         "start": lambda: start_audio_supervisor(p)},
        {"name": "epicenter_standard_watch", "pid_files": [p["memory_map"] / "shadow" / "epicenter_standard" / "watch.pid"],
         "cmdline": "run6/scripts/epicenter_standard_watch.py",
         "stop_files": stops["epicenter_standard_watch"],
         "start": lambda: start_epicenter_standard_watch(p)},
        {"name": "shadow_watch", "pid_files": [p["memory_map"] / "shadow" / "watcher.pid"],
         "cmdline": "run6/scripts/shadow_watch.py",
         "stop_files": stops["shadow_watch"],
         "start": lambda: start_shadow_watch(p)},
        {"name": "voice_shadow_pipeline",
         "pid_files": [p["iris"] / "jobs" / "voice-ownership" / "logs" / "shadow_pipeline" / "watcher.pid"],
         "cmdline": "shadow_pipeline/shadow_watcher.py run",
         "stop_files": stops["voice_shadow_pipeline"],
         "start": lambda: start_voice_shadow_pipeline(p)},
        {"name": "qwen_closeout_shadow",
         "pid_files": [p["iris"] / "jobs" / "voice-ownership" / "context_cortex" / "shadow_logs" / "qwen_closeout" / "waiter.pid"],
         "cmdline": "qwen_closeout_shadow.py run",
         "stop_files": stops["qwen_closeout_shadow"],
         "start": lambda: start_qwen_closeout_shadow(p)},
        {"name": "launch_listener",
         "pid_files": [p["iris"] / "jobs" / "voice-ownership" / "launcher" / "logs" / "launch_listener.pid"],
         "cmdline": "box_launch_listener.py run",
         "stop_files": stops["launch_listener"],
         "start": lambda: start_launch_listener(p)},
    ]



TZ = ZoneInfo("America/Phoenix")

# Stale-guard defaults (2026-11-28, call 5221603d). The watcher writes health every
# POLL_S=0.5 s while a call is live and IDLE_POLL_S=2.0 s when idle, so 180 s is a
# clear margin (2–3 minutes) and will not trip on a slow but finite turn build.
SHADOW_ALERT_PREFIX = "shadow_pipeline_stale_"


def _shadow_cfg():
    return {
        "stale_s": float(os.environ.get("BOX_KEEPALIVE_SHADOW_STALE_S", "180")),
        "cooldown_s": float(os.environ.get("BOX_KEEPALIVE_SHADOW_COOLDOWN_S", "300")),
        "cap": int(os.environ.get("BOX_KEEPALIVE_SHADOW_RESTART_CAP", "3")),
        "window_s": float(os.environ.get("BOX_KEEPALIVE_SHADOW_RESTART_WINDOW_S", "3600")),
        "kill_wait_s": float(os.environ.get("BOX_KEEPALIVE_SHADOW_KILL_WAIT_S", "5")),
    }


def shadow_health_path(p=None):
    env = os.environ.get("BOX_KEEPALIVE_SHADOW_HEALTH")
    if env:
        return Path(env)
    iris = (p or paths())["iris"]
    return iris / "jobs" / "voice-ownership" / "logs" / "shadow_pipeline" / "health.json"


def alerts_root():
    return Path(os.environ.get("BOX_KEEPALIVE_ALERTS", str(ROOT / "alerts")))


def _iso(ts=None):
    t = datetime.fromtimestamp(ts if ts is not None else time.time(), TZ)
    return t.strftime("%Y-%m-%d %H:%M:%S MST")


def _stamp_slug(ts=None):
    t = datetime.fromtimestamp(ts if ts is not None else time.time(), TZ)
    return t.strftime("%Y%m%d-%H%M%S")


def _atomic_write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _append_alerts_log(event):
    logp = alerts_root() / "alerts.log"
    logp.parent.mkdir(parents=True, exist_ok=True)
    with open(logp, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def read_health_at_unix(path):
    """Return (at_unix or None, err). err is None, 'missing', or 'unreadable'."""
    path = Path(path)
    if not path.is_file():
        return None, "missing"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None, "unreadable"
    if not isinstance(data, dict):
        return None, "unreadable"
    try:
        at = data.get("at_unix")
        if at is None:
            return None, "missing_at_unix"
        return float(at), None
    except (TypeError, ValueError):
        return None, "unreadable"


def restart_state_path():
    return STATE / "shadow_pipeline_restarts.json"


def load_restarts():
    try:
        data = json.loads(restart_state_path().read_text(encoding="utf-8"))
        stamps = data.get("restarts") if isinstance(data, dict) else data
        return [float(t) for t in (stamps or [])]
    except (OSError, ValueError, TypeError):
        return []


def save_restarts(stamps):
    _atomic_write_json(restart_state_path(), {"restarts": list(stamps)})


def recent_restarts(now, window_s):
    return [t for t in load_restarts() if now - t <= window_s]


def record_restart(now, window_s):
    stamps = [t for t in load_restarts() if now - t <= window_s * 2]
    stamps.append(now)
    save_restarts(stamps)
    return stamps


def terminate_pid(pid, wait_s=None, kill_fn=None, alive_fn=None, sleep_fn=None):
    """SIGTERM, then SIGKILL if the pid is still alive after wait_s. Never signals pid <= 1."""
    kill_fn = kill_fn or os.kill
    alive_fn = alive_fn or pid_alive
    sleep_fn = sleep_fn or time.sleep
    wait_s = _shadow_cfg()["kill_wait_s"] if wait_s is None else wait_s
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return {"term": False, "kill": False, "error": "bad pid"}
    if pid <= 1:
        return {"term": False, "kill": False, "error": "refused pid <= 1"}
    try:
        kill_fn(pid, signal.SIGTERM)
    except (OSError, ProcessLookupError) as e:
        return {"term": False, "kill": False, "error": f"{type(e).__name__}: {e}", "alive": alive_fn(pid)}
    deadline = time.time() + max(0.0, float(wait_s))
    while time.time() < deadline:
        if not alive_fn(pid):
            return {"term": True, "kill": False, "alive": False}
        sleep_fn(min(0.2, max(0.0, deadline - time.time())))
    if not alive_fn(pid):
        return {"term": True, "kill": False, "alive": False}
    try:
        kill_fn(pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    # Wait long enough for the pid to leave the table so shadow_watcher.py start
    # will not see it as "already running" (it checks /proc/<pid>/cmdline).
    deadline2 = time.time() + 2.0
    while time.time() < deadline2:
        if not alive_fn(pid):
            return {"term": True, "kill": True, "alive": False}
        sleep_fn(0.1)
    return {"term": True, "kill": True, "alive": alive_fn(pid)}


def list_active_shadow_alerts():
    active = alerts_root() / "active"
    if not active.is_dir():
        return []
    return sorted(active.glob(SHADOW_ALERT_PREFIX + "*.json"))


def raise_shadow_alert(now, pid, stale_s, reason, extra=None):
    """Open or update a RED alert in the audio-pipe JSON shape, different filename prefix."""
    root = alerts_root()
    active = root / "active"
    active.mkdir(parents=True, exist_ok=True)
    existing = list_active_shadow_alerts()
    alert = {
        "id": None,
        "severity": "RED",
        "kind": "shadow_pipeline_stale",
        "flag": "red-flag-failure",
        "active": True,
        "opened_at": _iso(now),
        "opened_unix": now,
        "pid": pid,
        "stale_s": None if stale_s is None else round(float(stale_s), 1),
        "reason": reason,
        "resolved_at": None,
        "duration_s": None,
        "paths": {"status": str(root / "status.json"), "this": None},
    }
    if extra:
        alert.update(extra)
    if existing:
        dest = existing[0]
        prev = {}
        try:
            prev = json.loads(dest.read_text(encoding="utf-8")) or {}
        except (OSError, ValueError, TypeError):
            prev = {}
        if prev.get("opened_unix"):
            alert["opened_at"] = prev.get("opened_at") or alert["opened_at"]
            alert["opened_unix"] = prev["opened_unix"]
            alert["id"] = prev.get("id") or dest.stem
        else:
            alert["id"] = prev.get("id") or dest.stem
        alert["last_update"] = _iso(now)
        alert["paths"]["this"] = str(dest)
        _atomic_write_json(dest, alert)
        return dest, alert, False
    slug = _stamp_slug(now)
    dest = active / f"{SHADOW_ALERT_PREFIX}{slug}.json"
    alert["id"] = dest.stem
    alert["paths"]["this"] = str(dest)
    _atomic_write_json(dest, alert)
    _append_alerts_log({"at": _iso(now), "event": "RED", "id": alert["id"], "path": str(dest), "reason": reason})
    return dest, alert, True


def resolve_shadow_alerts(now, how="health.json is fresh again"):
    """Move any active shadow-pipeline stale flags to resolved/ and log RESOLVED."""
    moved = []
    resolved_dir = alerts_root() / "resolved"
    for path in list_active_shadow_alerts():
        try:
            alert = json.loads(path.read_text(encoding="utf-8")) or {}
        except (OSError, ValueError, TypeError):
            alert = {}
        started = float(alert.get("opened_unix") or now)
        alert["active"] = False
        alert["resolved_at"] = _iso(now)
        alert["resolved_unix"] = now
        alert["duration_s"] = round(max(0.0, now - started), 1)
        alert["resolved_how"] = how
        resolved_dir.mkdir(parents=True, exist_ok=True)
        dest = resolved_dir / path.name
        _atomic_write_json(dest, alert)
        try:
            if path.exists() and path.resolve() != dest.resolve():
                path.unlink()
        except OSError:
            pass
        _append_alerts_log({
            "at": _iso(now), "event": "RESOLVED", "id": alert.get("id"),
            "path": str(dest), "duration_s": alert["duration_s"], "how": how,
        })
        moved.append(str(dest))
    return moved


def patch_status_shadow_red():
    """Best-effort: surface active shadow flags on status.json without setting active_red.

    pipe_watchdog rewrites status.json every ~2 s; a matching hook there keeps the field
    after that rewrite. This write is so the flag is visible immediately.
    """
    root = alerts_root()
    status_path = root / "status.json"
    try:
        doc = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else {}
        if not isinstance(doc, dict):
            doc = {}
    except (OSError, ValueError, TypeError):
        return
    flags = []
    for f in list_active_shadow_alerts():
        try:
            a = json.loads(f.read_text(encoding="utf-8")) or {}
        except (OSError, ValueError, TypeError):
            continue
        if a.get("active") and a.get("severity") == "RED":
            flags.append({"path": str(f), "opened_at": a.get("opened_at"), "summary": a.get("reason")})
    doc["shadow_pipeline_red"] = flags
    # Never flip active_red: that field drives the audio-pipe routine and the llama guard.
    try:
        _atomic_write_json(status_path, doc)
    except OSError:
        pass


def check_voice_shadow(spec, pid, source):
    """If the voice shadow watcher is alive but its health file is stale, flag and restart."""
    now = time.time()
    cfg = _shadow_cfg()
    health_path = shadow_health_path()
    at_unix, err = read_health_at_unix(health_path)
    if err == "unreadable":
        log(f"source={source} voice_shadow_pipeline pid {pid} health.json unreadable; leaving it alone this cycle")
        return {"action": "already", "pid": pid, "health": "unreadable"}

    if at_unix is None:
        stale_s = None
        is_stale = True
        age_note = f"health.json {err or 'missing'}"
    else:
        stale_s = now - at_unix
        is_stale = stale_s > cfg["stale_s"]
        age_note = f"health age {stale_s:.1f}s (threshold {cfg['stale_s']:.0f}s)"

    if not is_stale:
        moved = resolve_shadow_alerts(now, how="health.json is fresh again")
        if moved:
            patch_status_shadow_red()
            log(f"source={source} voice_shadow_pipeline health fresh again ({age_note}); resolved {len(moved)} flag(s)")
        row = {"action": "already", "pid": pid, "health_age_s": None if stale_s is None else round(stale_s, 1)}
        if moved:
            row["resolved"] = moved
        return row

    reason = (
        f"Voice shadow pipeline watcher pid {pid} is alive but {age_note}. "
        f"A frozen watcher stays up, so a pid-alive check cannot see it. "
        f"This is a shadow-pipeline freeze, not an audio-pipe drop."
    )
    recents = recent_restarts(now, cfg["window_s"])
    last = max(recents) if recents else 0.0
    cooldown_left = (last + cfg["cooldown_s"]) - now if last else 0.0

    if len(recents) >= cfg["cap"]:
        reason_cap = (
            reason
            + f" Already restarted {len(recents)} times in the last {cfg['window_s']:.0f}s "
            f"(cap {cfg['cap']}); not restarting again."
        )
        dest, alert, _new = raise_shadow_alert(now, pid, stale_s, reason_cap, extra={"restart_capped": True})
        patch_status_shadow_red()
        log(f"source={source} voice_shadow_pipeline STALE {age_note} pid {pid} restart cap reached; flag {dest}")
        return {"action": "stale_capped", "pid": pid, "alert_path": str(dest),
                "health_age_s": None if stale_s is None else round(stale_s, 1)}

    if cooldown_left > 0:
        dest, alert, _new = raise_shadow_alert(now, pid, stale_s, reason + f" Cooldown {cooldown_left:.0f}s left; not restarting yet.")
        patch_status_shadow_red()
        log(f"source={source} voice_shadow_pipeline STALE {age_note} pid {pid} cooldown {cooldown_left:.0f}s; flag {dest}")
        return {"action": "stale_cooldown", "pid": pid, "alert_path": str(dest),
                "cooldown_s": round(cooldown_left, 1),
                "health_age_s": None if stale_s is None else round(stale_s, 1)}

    dest, alert, new_flag = raise_shadow_alert(now, pid, stale_s, reason)
    patch_status_shadow_red()
    term = terminate_pid(pid)
    record_restart(now, cfg["window_s"])
    log(f"source={source} voice_shadow_pipeline STALE {age_note} pid {pid} flag {dest} terminate {term}")
    row = {
        "action": "stale_restarted",
        "pid": pid,
        "alert_path": str(dest),
        "terminated": term,
        "health_age_s": None if stale_s is None else round(stale_s, 1),
    }
    try:
        r = spec["start"]()
        time.sleep(0.2)
        new_pid = running(spec)
        row["pid"] = new_pid or pid
        if new_pid:
            row["action"] = "stale_restarted"
        else:
            row["action"] = "stale_start_failed"
        extra = (getattr(r, "stdout", None) or "").strip().replace("\n", " ")[:200]
        log(f"source={source} voice_shadow_pipeline {row['action']} pid {row['pid']} {extra}")
    except Exception as e:  # noqa: BLE001
        row["action"] = "stale_start_error"
        log(f"source={source} voice_shadow_pipeline start_error {type(e).__name__}: {str(e)[:160]}")
    return row


def ensure(source="unknown", force=True, service_specs=None):
    STATE.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    thr = STATE / "last_ensure"
    if not force:
        try:
            if time.time() - thr.stat().st_mtime < THROTTLE_S:
                return {"throttled": True, "services": []}
        except OSError:
            pass
    thr.write_text(str(time.time()))
    source = os.environ.get("BOX_KEEPALIVE_SOURCE", source)
    hold = STATE / "KEEPALIVE_STOP"
    if hold.is_file():
        log(f"source={source} skipped (KEEPALIVE_STOP present); Drayden asked that Iris project processes stay down")
        return {"ok": True, "skipped": "KEEPALIVE_STOP", "results": []}
    out = []
    for s in (service_specs if service_specs is not None else specs()):
        row = {"name": s["name"], "action": None, "pid": None, "stop_file": None}
        held = first_existing(s["stop_files"])
        pid = running(s)
        if held:
            row["action"] = "skipped_stop"
            row["stop_file"] = str(held)
            row["pid"] = pid
            log(f"source={source} {s['name']} skipped (stop file {held.name} present)" + (f" pid {pid}" if pid else ""))
        elif pid:
            if s["name"] == "voice_shadow_pipeline":
                row.update(check_voice_shadow(s, pid, source))
            else:
                row["action"] = "already"
                row["pid"] = pid
        else:
            try:
                r = s["start"]()
                time.sleep(0.2)
                row["pid"] = running(s)
                row["action"] = "started" if row["pid"] else "start_failed"
                extra = (r.stdout or "").strip().replace("\n", " ")[:200]
                log(f"source={source} {s['name']} {row['action']} pid {row['pid']} {extra}")
            except Exception as e:  # noqa: BLE001
                row["action"] = "start_error"
                log(f"source={source} {s['name']} start_error {type(e).__name__}: {str(e)[:160]}")
        out.append(row)
    return {"throttled": False, "source": source, "services": out}


def status():
    rows = []
    for s in specs():
        held = first_existing(s["stop_files"])
        pid = running(s)
        rows.append({"name": s["name"], "running": bool(pid), "pid": pid,
                     "held": str(held) if held else None})
    return rows


def main(argv=None):
    argv = list(argv or sys.argv[1:])
    cmd = (argv[0] if argv else "ensure")
    if cmd not in ("ensure", "once", "status"):
        print("usage: ensure_daemons.py ensure|once|status", file=sys.stderr)
        return 2
    if cmd == "status":
        print(json.dumps(status(), indent=2))
        return 0
    res = ensure(source=os.environ.get("BOX_KEEPALIVE_SOURCE", "cli"), force=(cmd == "ensure"))
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
