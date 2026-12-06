"""ONE-RUN resume of the 20-turn baseline WITHOUT the call_live gate (Drayden's order, 2026-11-28 about 2:35 PM MST).

Reuses run_baseline_when_idle.py unchanged on disk and overrides, in memory only:
  - unsafe_reason(): ignores call_live; still stops on stale/unreadable status, active_red, supervisor_red
  - start_guard(): starts audio_guard WITHOUT GUARD_CALL_LIVE (guard kills only on a real audio RED)
  - run_replay(): runs replay_nogate_once.py (same replay.main, stop check without call_live)
Finished turns are never redone (remaining_keys). Same nice 19 / 2 threads. cortex_config untouched.
Delete or ignore this file after the run; the normal waiter keeps the call_live gate.
"""
import os, subprocess, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_baseline_when_idle as W


def unsafe_reason():
    s = W.status()
    if s.get("_stale"):
        return f"stale_or_unreadable status age={s.get('_age_s')} err={s.get('_err')}"
    if s.get("active_red") or s.get("supervisor_red"):
        return f"audio_red active_red={s.get('active_red')} supervisor_red={s.get('supervisor_red')}"
    return None  # call_live deliberately ignored for this one run


def start_guard():
    env = os.environ.copy()
    env.pop("GUARD_CALL_LIVE", None)
    stop = HERE / "GUARD_STOP"
    if stop.exists():
        stop.unlink()
    if (HERE / "AUDIO_RED_STOPPED").exists():
        W.wlog("AUDIO_RED_STOPPED present; not starting; a real RED stop mark needs a look")
        return
    if subprocess.run(["pgrep", "-f", "audio_guard.py"], capture_output=True, text=True).stdout.split():
        W.wlog("audio_guard already running")
        return
    with (W.LOGS / "audio_guard.out").open("a") as out:
        subprocess.Popen(["nice", "-n", "19", "ionice", "-c3", "python3", "-u", str(HERE / "audio_guard.py")],
                         cwd=str(HERE), env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(1)
    W.wlog("audio_guard started WITHOUT GUARD_CALL_LIVE (kills only on a real audio RED)")


def run_replay(keys):
    cmd = ["python3", "-u", str(HERE / "replay_nogate_once.py"), W.OUT_NAME, ",".join(keys)]
    W.wlog(f"replay (call_live gate bypassed, one run) starting {len(keys)} turns: {keys}")
    with W.STDOUT.open("a") as out:
        out.write(f"\n----- start {W.now()} NOGATE keys={keys} -----\n"); out.flush()
        proc = subprocess.Popen(cmd, cwd=str(HERE), stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        proc.wait()
    W.wlog(f"replay process exited rc={proc.returncode}")
    return proc.returncode


W.unsafe_reason = unsafe_reason
W.start_guard = start_guard
W.run_replay = run_replay
if __name__ == "__main__":
    raise SystemExit(W.main())
