#!/usr/bin/env python3
"""Thread holder demon (Daemon-First Continuity, Dec 5, 2026; go-ahead Drayden, call 06754e34, 3:54 PM MST).

Spec: /workspace/iris/ai-memory/design/Daemon_First_Continuity_2026-12-05.md

Holds the thread of context between Iris's appearances so nothing is rebuilt from scratch.
  * polls the Awareness Core chain (mtime + packet sha) every POLL_S seconds; READ-ONLY on the chain
  * on a new cycle: WAL entry (fsync) -> rebuild warm thread (every line verbatim, both sides, time, surface,
    weight on landing) -> passive weighted-map bookkeeping -> mirror stage -> flush state -> WAL done
  * heartbeat file every POLL_S for the external watchdog (watchdog.py)
  * SIGTERM = graceful flush + exit (the watchdog's scheduled recycle boots the next instance from that flush)
  * weekly self-review (self_review.py) is the ONE narrow chain exception, via the sha-gated
    awareness_core_chat receive -> commit path only; skipped while a call / close-out holds the chain.

Never: writes/locks awareness_chain.json or carried_state.json, runs epicenter.py open, runs chat_closeout,
starts the old epicenter daemon, touches the 60 Hz window, or runs any local language model.
Writes only under /workspace/iris/jobs/thread-holder/ plus the weighted-memory module's own files
(ai-memory/memory_weights.json, ai-memory/hot/memory_focus.md) through that module's safe_write, after a backup.

CLI: thread_holder.py run | once | status | self-review --dry-run | self-review --test-copy
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402
import warm_thread as WT  # noqa: E402
import weighted_bridge as WB  # noqa: E402
import mirror as MR  # noqa: E402

POLL_S = 3.0
_STOP = {"flag": False}


def _on_term(signum, frame):
    _STOP["flag"] = True


def chain_probe() -> dict:
    """Read-only: mtime + packet sha/cycle. Never locks or writes the chain."""
    p = C.CHAIN
    try:
        st = p.stat()
        d = json.loads(p.read_text(encoding="utf-8"))
        return {"ok": True, "mtime": st.st_mtime, "sha": d.get("sha"), "cycle": d.get("cycle"),
                "prev": d.get("chain"), "written_at": d.get("written_at"), "session": d.get("session"),
                "file_sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": repr(e)[:200]}


def apply_cycle(state: dict, probe: dict, reason: str) -> dict:
    seq = C.wal_append("cycle", {"sha": probe["sha"], "cycle": probe["cycle"], "reason": reason})
    packet = json.loads(C.CHAIN.read_text(encoding="utf-8"))
    if packet.get("sha") != probe["sha"]:   # chain moved between probe and read; next poll catches it
        C.wal_append("abort", {"ref": seq, "why": "chain moved during read"})
        return state
    meta = WT.build(packet, state)
    wb = WB.bookkeep(meta, state)
    mr = MR.stage(meta)
    state.update(last_sha=probe["sha"], last_cycle=probe["cycle"], last_mtime=probe["mtime"],
                 last_build_at=C.now_s(), last_build_reason=reason, wal_seq=seq,
                 weighted=wb, mirror=mr, counts=meta["counts"], pointer=meta["pointer"])
    C.flush_state(state)
    C.wal_append("done", {"ref": seq, "sha": probe["sha"]})
    for r in state.pop("replay_refs", None) or []:      # replayed entries are finished by this rebuild
        C.wal_append("done", {"ref": r, "replayed_by": seq, "sha": probe["sha"]})
    C.flush_state(state)
    C.log("cycle_applied", sha=probe["sha"], cycle=probe["cycle"], reason=reason, lines=meta["counts"]["lines"],
          weighted=wb.get("summary"), mirror=mr.get("files"))
    return state


def recover() -> tuple[dict, str]:
    """Boot from the last flush, then replay any WAL cycle that has no matching 'done'."""
    state = C.load_state()
    pend = C.wal_pending(state.get("wal_seq", 0))
    note = f"booted from flush (last_sha={state.get('last_sha')}, flushed_at={state.get('flushed_at')})"
    if pend:
        state["wal_replays"] = int(state.get("wal_replays", 0)) + 1
        note += f"; WAL replay of {len(pend)} unfinished entr{'y' if len(pend) == 1 else 'ies'} {[p['seq'] for p in pend]}"
        state["last_sha"] = None   # force rebuild for the current chain sha (idempotent)
        state["replay_refs"] = [p["seq"] for p in pend]
    if not C.WARM.exists():
        state["last_sha"] = None
        note += "; warm thread missing -> rebuild"
    return state, note


def run() -> int:
    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)
    C.write_pid(C.PIDFILE)
    state, note = recover()
    state.setdefault("first_boot_at", C.now_s())
    state["boots"] = int(state.get("boots", 0)) + 1
    state["booted_at"] = C.now_s()
    state["pid"] = os.getpid()
    if not state.get("next_self_review_at"):
        state["next_self_review_at"] = (datetime.now().astimezone() + timedelta(days=7)).isoformat(timespec="seconds")
    C.wal_append("boot", {"pid": os.getpid(), "note": note})
    C.flush_state(state)
    C.log("boot", pid=os.getpid(), note=note)
    import self_review as SR
    while not _STOP["flag"]:
        C.heartbeat(state)
        pr = chain_probe()
        if pr["ok"] and pr["sha"] and (pr["sha"] != state.get("last_sha")):
            try:
                state = apply_cycle(state, pr, "boot-rebuild" if state.get("last_sha") is None else "new-cycle")
            except Exception as e:  # noqa: BLE001
                C.log("cycle_error", error=repr(e)[:300])
        try:
            state = SR.maybe_run(state)
        except Exception as e:  # noqa: BLE001
            C.log("self_review_error", error=repr(e)[:300])
        for _ in range(int(POLL_S * 10)):
            if _STOP["flag"]:
                break
            time.sleep(0.1)
    # graceful: flush warm state, mark it, exit
    C.wal_append("recycle_flush", {"pid": os.getpid()})
    state["flushed_by"] = f"graceful stop pid {os.getpid()}"
    C.flush_state(state)
    C.log("graceful_stop", pid=os.getpid(), last_sha=state.get("last_sha"))
    try:
        if C.PIDFILE.read_text().strip() == str(os.getpid()):
            C.PIDFILE.unlink()
    except Exception:
        pass
    return 0


def main(argv=None) -> int:
    a = list(argv if argv is not None else sys.argv[1:]) or ["status"]
    if a[0] == "run":
        return run()
    if a[0] == "once":
        state, note = recover()
        pr = chain_probe()
        state = apply_cycle(state, pr, "once")
        print(json.dumps({"note": note, "pointer": state.get("pointer"), "counts": state.get("counts")}, indent=1))
        return 0
    if a[0] == "status":
        print(json.dumps({"state": C.load_state(), "chain": chain_probe(), "heartbeat": C.read_heartbeat(),
                          "pid": C.read_pid(C.PIDFILE), "watchdog_pid": C.read_pid(C.WD_PIDFILE)},
                         indent=1, ensure_ascii=False, default=str)[:6000])
        return 0
    if a[0] == "self-review":
        import self_review as SR
        return SR.cli(a[1:])
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
