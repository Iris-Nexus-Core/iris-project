#!/usr/bin/env python3
"""Start Iris box daemons that should stay up, and leave alone anything deliberately stopped.

Stdlib only, no model, no network, no audio pull or recognizer. Safe to run often: each start
path is idempotent, stop/off files are never removed here, and a throttle keeps hooks quiet.

Targets: voice_monitor, epicenter_daemon, rolling_follower, call_start_watcher, beats_from_fan, audio_supervisor (2026-11-27), epicenter_standard_watch, shadow_watch (2026-11-28), voice_shadow_pipeline (2026-11-28 3:18 PM MST).
Hosts (call this, are not started by it): thinking_box, pipe_watchdog, ~/.bashrc / login.

Usage:
  ensure_daemons.py ensure   # check and start anything missing (bashrc, manual, tests)
  ensure_daemons.py once     # same, but skip if a check ran in the last 30 s (loop hooks)
  ensure_daemons.py status
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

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
        "voice_monitor": [],
        "epicenter_daemon": [p["epicenter"] / "state" / "DAEMON_STOP"],
        "rolling_follower": [p["rolling_follower"] / "state" / "DAEMON_STOP"],
        "call_start_watcher": [p["watcher"] / "STOP"],
        "beats_from_fan": [enrich / "state" / "BEATS_STOP", *guest, *helper],
        "epicenter_standard_watch": [
            p["memory_map"] / "shadow" / "epicenter_standard" / "STOP"
        ],
        "shadow_watch": [p["memory_map"] / "shadow" / "WATCHER_STOP"],
        "voice_shadow_pipeline": [p["iris"] / "jobs" / "voice-ownership" / "logs" / "shadow_pipeline" / "WATCHER_STOP"],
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
    ]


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
