#!/usr/bin/env python3
"""Box-side mic pipe check (2026-12-01, Drayden t3346u + launcher auto-check). Quick, no audio recorded.

flowing(): the PC mic frames are really arriving and being handed to the box ASR: pc_hosted_pull (mic) reports
capturing with frames increasing over ~2.5 s AND its fan-out to the ASR client (port 18800) has a client whose
sent_msgs is increasing. Connected-but-dry (the 11:35 AM to 1:49 PM MST failure) reads as not flowing.
heal(): kill the mic feeder (pc_hosted_pull mic) and the mic ASR process by the pids in the supervisor status; the audio
supervisor respawns them; wait up to ~45 s for flowing.
ensure(): flowing -> else heal -> recheck. Returns (ok, detail). CLI: python3 pipe_check.py [check|ensure]
"""
import json, os, signal, sys, time
from pathlib import Path

SHM = Path("/dev/shm/iris-audio")
PULL = SHM / "pc_hosted_pull_status.json"
SUP = SHM / "audio_supervisor_status.json"
WORDS = SHM / "words.jsonl"


def _j(p):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return {}


def _snap():
    s = _j(PULL)
    return {"capturing": bool(s.get("capturing")), "connected": bool(s.get("connected")), "frames": int(s.get("frames") or 0),
            "clients": int((s.get("fanout") or {}).get("clients") or 0), "sent": int((s.get("fanout") or {}).get("sent_msgs") or 0),
            "t": float(s.get("t") or 0), "reason": s.get("reason"), "last_error": s.get("last_error")}


def flowing(wait_s=2.5):
    a = _snap(); time.sleep(wait_s); b = _snap()
    fresh = time.time() - b["t"] < 5
    ok = fresh and b["capturing"] and b["frames"] > a["frames"] and b["clients"] >= 1 and b["sent"] > a["sent"]
    words_age = round(time.time() - WORDS.stat().st_mtime, 1) if WORDS.exists() else None
    return ok, {"frames_delta": b["frames"] - a["frames"], "capturing": b["capturing"], "connected": b["connected"],
                "asr_clients": b["clients"], "asr_sent_delta": b["sent"] - a["sent"], "status_fresh": fresh,
                "words_file_age_s": words_age, "last_error": b["last_error"]}


def heal(log=print, wait_s=45):
    jobs = _j(SUP).get("jobs") or {}
    pids = [p for k in ("pull_mic", "asr_mic") for p in (jobs.get(k) or {}).get("pids") or []]
    log(f"pipe heal: restarting mic feeder + mic ASR (pids {pids}); the audio supervisor respawns them")
    for p in pids:
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    t0 = time.time(); time.sleep(8)
    while time.time() - t0 < wait_s:
        ok, d = flowing(2.5)
        if ok:
            return True, d
        time.sleep(3)
    return False, d


def ensure(log=print):
    ok, d = flowing()
    log(f"pipe check: flowing={ok} {d}")
    if ok:
        return True, d
    ok, d = heal(log)
    log(f"pipe recheck after heal: flowing={ok} {d}")
    return ok, d


if __name__ == "__main__":
    if sys.argv[1:] == ["ensure"]:
        ok, d = ensure()
    else:
        ok, d = flowing(); print(ok, d)
    sys.exit(0 if ok else 1)
