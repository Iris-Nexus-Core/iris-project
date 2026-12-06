"""Same replay.main, but the per-turn stop check ignores call_live (one-run order). Everything else is replay.py as is."""
import sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
from context_cortex import replay as R

def stop_requested():
    s = R.status()
    if s.get("active_red") or s.get("supervisor_red"):   # includes stale/unreadable status
        return f"status active_red={s.get('active_red')} supervisor_red={s.get('supervisor_red')} (call_live ignored this run)"
    if (R.HERE / "AUDIO_RED_STOPPED").exists() or (R.HERE / "REPLAY_STOP").exists():
        return "guard stop file present"
    return None

R.stop_requested = stop_requested
if __name__ == "__main__":
    ks = sys.argv[2].split(",") if len(sys.argv) > 2 else None
    R.main(ks, sys.argv[1] if len(sys.argv) > 1 else "shadow_run")
