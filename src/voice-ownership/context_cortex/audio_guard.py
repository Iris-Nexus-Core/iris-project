"""Audio guard: while inference runs, poll the alert status every 2 s. If an audio RED is active (status.json
active_red, supervisor_red non-empty, or any active audio_pipe_*.json with severity RED), kill every llama process
started from this folder and record the event. Read-only on audio files."""
import json, os, signal, subprocess, sys, time
from pathlib import Path
ST = Path("/workspace/iris/alerts/status.json")
ACT = Path("/workspace/iris/alerts/active")
LOG = Path(__file__).parent / "shadow_logs" / "audio_guard.jsonl"
HERE = str(Path(__file__).parent)

def red_now():
    try:
        s = json.loads(ST.read_text())
        if s.get("call_live") and os.environ.get("GUARD_CALL_LIVE") == "1":
            return f"status.json call_live=True ({s.get('call_evidence')})"
        if s.get("active_red") or s.get("supervisor_red"):
            return f"status.json active_red={s.get('active_red')} supervisor_red={s.get('supervisor_red')}"
    except Exception:
        pass
    if ACT.is_dir():
        for f in ACT.glob("audio_pipe_*.json"):
            try:
                d = json.loads(f.read_text())
                if d.get("active", True) and str(d.get("severity", "")).upper() == "RED":
                    return f"active alert {f.name}"
            except Exception:
                continue
    return None

def llama_pids():
    out = subprocess.run(["pgrep", "-f", HERE + "/runtime/"], capture_output=True, text=True).stdout.split()
    return [int(p) for p in out if int(p) != os.getpid()]

def log(ev):
    ev["at"] = time.strftime("%Y-%m-%d %H:%M:%S MST")
    with LOG.open("a") as f:
        f.write(json.dumps(ev) + "\n")

if __name__ == "__main__":
    stop = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(HERE) / "GUARD_STOP"
    log({"event": "guard_start"})
    while not stop.exists():
        r = red_now()
        if r:
            pids = llama_pids()
            for p in pids:
                try: os.kill(p, signal.SIGKILL)
                except Exception: pass
            log({"event": "audio_red_kill", "reason": r, "killed": pids})
            (Path(HERE) / "AUDIO_RED_STOPPED").write_text(r + "\n")
            time.sleep(10)
        time.sleep(2)
    log({"event": "guard_stop"})
