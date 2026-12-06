"""Wait until no call is live, then run a clean 20-turn shadow baseline.

Does not change prompt caps, live flags, packager, or audio files.
Starts llama-server only after call_live and audio RED are clear.
If a call or RED opens mid-run, the audio guard kills the server and this
script waits again, then resumes only unfinished turns.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGS = HERE / "shadow_logs"
ST = Path("/workspace/iris/alerts/status.json")
OUT_NAME = "shadow_run_baseline_2026-11-28"
JSONL = LOGS / f"{OUT_NAME}.jsonl"
STDOUT = LOGS / f"replay_stdout_{OUT_NAME}.log"
LLAMA_LOG = LOGS / f"llama_server_{OUT_NAME}.log"
STATE = LOGS / "baseline_waiter_state.json"
WAITER_LOG = LOGS / "baseline_waiter.log"
PIDFILE = LOGS / "baseline_waiter.pid"
KEYS = [
    "71ad9f5e#0", "71ad9f5e#5", "71ad9f5e#11", "71ad9f5e#14", "71ad9f5e#17",
    "7d6e45f6#2", "7d6e45f6#4", "7d6e45f6#9",
    "488d4e67#0", "488d4e67#3", "488d4e67#6", "488d4e67#9", "488d4e67#12",
    "488d4e67#14", "488d4e67#16", "488d4e67#22", "488d4e67#24", "488d4e67#28",
    "488d4e67#32", "488d4e67#40",
]
SERVER = [
    str(HERE / "run_low.sh"),
    str(HERE / "runtime/llama-b12823/llama-server"),
    "-m", str(HERE / "models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"),
    "-t", "2", "-c", "8192", "--port", "18931", "-np", "1",
]


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S MST")


def wlog(msg):
    line = f"{now()} {msg}"
    print(line, flush=True)


def set_state(**kw):
    st = {"at": now(), "pid": os.getpid(), **kw}
    try:
        prev = json.loads(STATE.read_text()) if STATE.exists() else {}
        prev.update(st)
        st = prev
    except Exception:
        pass
    STATE.write_text(json.dumps(st, indent=2) + "\n")


def status():
    try:
        s = json.loads(ST.read_text())
        age = time.time() - float(s.get("updated_unix") or 0)
        s["_age_s"] = round(age, 1)
        s["_stale"] = age > 180
        return s
    except Exception as e:
        return {"call_live": True, "active_red": True, "_stale": True, "_err": str(e)}


def unsafe_reason():
    s = status()
    if s.get("_stale"):
        return f"stale_or_unreadable status age={s.get('_age_s')} err={s.get('_err')}"
    if s.get("call_live"):
        return f"call_live evidence={s.get('call_evidence')}"
    if s.get("active_red") or s.get("supervisor_red"):
        return f"audio_red active_red={s.get('active_red')} supervisor_red={s.get('supervisor_red')}"
    return None


def safe_confirmed(seconds=10):
    """Require the all-clear to hold for a short window, not a single poll."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        r = unsafe_reason()
        if r:
            return r
        time.sleep(2)
    return unsafe_reason()


def remaining_keys():
    done = set()
    if JSONL.exists():
        for line in JSONL.read_text().splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            key = rec.get("key")
            if not key:
                continue
            err = (rec.get("error") or "") + " " + " ".join(rec.get("reasons") or [])
            interrupted = rec.get("used") != "cortex" and any(
                tok in err.lower()
                for tok in (
                    "remotedisconnected",
                    "connection refused",
                    "call_live",
                    "audio_red",
                    "closed connection",
                    "failed to establish",
                    "connection aborted",
                )
            )
            if not interrupted:
                done.add(key)
    return [k for k in KEYS if k not in done]


def llama_pids():
    out = subprocess.run(
        ["pgrep", "-f", str(HERE) + "/runtime/"],
        capture_output=True, text=True,
    ).stdout.split()
    return [int(p) for p in out if p.isdigit() and int(p) != os.getpid()]


def server_healthy():
    try:
        r = subprocess.run(
            ["curl", "-sf", "--max-time", "2", "http://127.0.0.1:18931/health"],
            capture_output=True, text=True,
        )
        return r.returncode == 0
    except Exception:
        return False


def stop_server():
    pids = llama_pids()
    for p in pids:
        try:
            os.kill(p, signal.SIGTERM)
        except Exception:
            pass
    time.sleep(1)
    for p in llama_pids():
        try:
            os.kill(p, signal.SIGKILL)
        except Exception:
            pass
    if pids:
        wlog(f"stopped llama pids {pids}")


def start_guard():
    # Do not start the guard while a call is live: GUARD_CALL_LIVE would write AUDIO_RED_STOPPED immediately.
    env = os.environ.copy()
    env["GUARD_CALL_LIVE"] = "1"
    stop = HERE / "GUARD_STOP"
    if stop.exists():
        stop.unlink()
    if (HERE / "AUDIO_RED_STOPPED").exists():
        (HERE / "AUDIO_RED_STOPPED").unlink()
        wlog("cleared AUDIO_RED_STOPPED before a safe start")
    already = subprocess.run(["pgrep", "-f", "audio_guard.py"], capture_output=True, text=True).stdout.split()
    if already:
        wlog(f"audio_guard already running pids={already}")
        return
    with (LOGS / "audio_guard.out").open("a") as out:
        subprocess.Popen(
            ["nice", "-n", "19", "ionice", "-c3", "python3", "-u", str(HERE / "audio_guard.py")],
            cwd=str(HERE), env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
        )
    time.sleep(1)
    wlog("audio_guard started")


def stop_guard():
    (HERE / "GUARD_STOP").write_text("baseline waiter stopping guard\n")
    time.sleep(3)
    # leave the stop file; next start_guard removes it


def start_server():
    if server_healthy():
        wlog("llama-server already healthy")
        return True
    stop_server()
    LLAMA_LOG.parent.mkdir(exist_ok=True)
    with LLAMA_LOG.open("a") as out:
        out.write(f"\n----- start {now()} -----\n")
        out.flush()
        subprocess.Popen(
            SERVER, cwd=str(HERE), stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
        )
    wlog("llama-server launch requested (nice 19, 2 threads, ctx 8192, port 18931)")
    for _ in range(90):
        r = unsafe_reason()
        if r:
            wlog(f"became unsafe during model load: {r}; stopping server")
            stop_server()
            return False
        if server_healthy():
            wlog("llama-server health ok")
            return True
        time.sleep(2)
    wlog("llama-server failed to become healthy within 180s")
    stop_server()
    return False


def run_replay(keys):
    cmd = ["python3", "-u", str(HERE / "replay.py"), OUT_NAME, ",".join(keys)]
    wlog(f"replay starting {len(keys)} turns: {keys}")
    with STDOUT.open("a") as out:
        out.write(f"\n----- start {now()} keys={keys} -----\n")
        out.flush()
        proc = subprocess.Popen(
            cmd, cwd=str(HERE), stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
        )
        # Poll: if we become unsafe, replay.py also checks before each turn;
        # the guard will kill the server. Wait for replay to exit.
        proc.wait()
    wlog(f"replay process exited rc={proc.returncode}")
    return proc.returncode


def main():
    PIDFILE.write_text(str(os.getpid()) + "\n")
    left = remaining_keys()
    set_state(state="waiting", reason="starting waiter", remaining=len(left),
              note="will not start llama-server until call_live is false and no audio RED")
    wlog(f"baseline waiter up pid={os.getpid()} remaining={left}")
    last_unsafe = None
    last_heartbeat = 0
    try:
        while True:
            left = remaining_keys()
            if not left:
                wlog("all 20 turns recorded; shutting down server and guard")
                stop_server()
                stop_guard()
                set_state(state="done", reason="all 20 turns recorded", remaining=0)
                return 0

            why = unsafe_reason()
            if why:
                if why != last_unsafe or time.time() - last_heartbeat > 60:
                    wlog(f"waiting: {why}; remaining {len(left)}/20")
                    set_state(state="waiting", reason=why, remaining=len(left))
                    last_unsafe = why
                    last_heartbeat = time.time()
                # Never leave a model loaded while a call is live.
                if llama_pids() or server_healthy():
                    wlog("unsafe while server present; stopping it")
                    stop_server()
                time.sleep(5)
                continue

            last_unsafe = None
            confirm = safe_confirmed(10)
            if confirm:
                wlog(f"clear flickered: {confirm}")
                set_state(state="waiting", reason=confirm, remaining=len(left))
                continue

            set_state(state="starting", reason="guards clear; starting guard+server", remaining=len(left))
            start_guard()
            if not start_server():
                set_state(state="waiting", reason="server start aborted or failed", remaining=len(left))
                time.sleep(5)
                continue

            set_state(state="running", reason="replay in progress", remaining=len(left))
            run_replay(left)
            # Loop: either done, or halted by a new call/RED, or an error.
            after = remaining_keys()
            if after == left:
                wlog("no new turns recorded; backing off 15s")
                time.sleep(15)
            else:
                wlog(f"progress: {20 - len(after)}/20 recorded, {len(after)} remaining")
    except Exception as e:
        wlog(f"waiter error: {type(e).__name__}: {e}")
        set_state(state="error", reason=f"{type(e).__name__}: {e}", remaining=len(remaining_keys()))
        raise
    finally:
        # If we are not done, still drop the model so a dead waiter cannot leave it running during a call.
        if remaining_keys():
            stop_server()
            set_state(state=json.loads(STATE.read_text()).get("state", "stopped") if STATE.exists() else "stopped",
                      remaining=len(remaining_keys()))
            wlog("waiter exiting with work remaining; server stopped")


if __name__ == "__main__":
    raise SystemExit(main())
