"""Shared paths and durable-write helpers for the thread holder demon. Writes only under this folder."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

HOME = Path(__file__).resolve().parent
IRIS = Path("/workspace/iris")
VO = IRIS / "jobs" / "voice-ownership"
CHAIN = VO / "api_loop_state" / "awareness_chain.json"           # READ-ONLY
CHAIN_LOG = VO / "api_loop_state" / "awareness_core_chat.jsonl"  # READ-ONLY
EPICENTER = IRIS / "ai-memory" / "hot" / "epicenter.md"          # READ-ONLY
CHAT_ARCHIVE = IRIS / "ai-memory" / "chat_archive"               # READ-ONLY
CAPTURE = Path("/workspace/voice-monitor/live-capture")          # READ-ONLY (written by voice_monitor.py)

STATE = HOME / "state"
WARM_DIR = HOME / "warm"
WARM = WARM_DIR / "warm_thread.jsonl"
WARM_META = WARM_DIR / "warm_thread_meta.json"
WARM_VIEW = WARM_DIR / "warm_thread_view.md"
RETRO_WEIGHTS = WARM_DIR / "retro_weights.json"   # Iris's retrospective seeds overlay; merged on every rebuild, never rebuilt
STATE_FILE = STATE / "flush.json"
WAL = STATE / "wal.jsonl"
HEARTBEAT = STATE / "heartbeat.json"
PIDFILE = STATE / "thread_holder.pid"
WD_PIDFILE = STATE / "watchdog.pid"
LOGS = HOME / "logs"
LOG = LOGS / "thread_holder.log.jsonl"
MIRROR = HOME / "mirror-stage"
for _d in (STATE, WARM_DIR, LOGS, MIRROR):
    _d.mkdir(parents=True, exist_ok=True)

_GUARD = {CHAIN.resolve(), (VO / "api_loop_state" / "carried_state.json").resolve(), EPICENTER.resolve()}


def now_s() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def _check(p: Path) -> Path:
    rp = Path(p).resolve()
    if rp in _GUARD or CHAT_ARCHIVE.resolve() in rp.parents:
        raise PermissionError(f"thread holder refuses to write {rp}")
    return rp


def atomic_write(p: Path, data: bytes) -> None:
    p = _check(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def write_json(p: Path, obj) -> None:
    atomic_write(p, (json.dumps(obj, ensure_ascii=False, indent=1, default=str) + "\n").encode("utf-8"))


def read_json(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def append_fsync(p: Path, obj) -> None:
    p = _check(p)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
        f.flush()
        os.fsync(f.fileno())


def log(event: str, **kw) -> None:
    append_fsync(LOG, {"at": now_s(), "event": event, "pid": os.getpid(), **kw})


# ---------------------------------------------------------------- write-ahead log
def _wal_rows():
    if not WAL.exists():
        return []
    out = []
    for line in WAL.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def wal_append(op: str, payload: dict) -> int:
    rows = _wal_rows()
    seq = (rows[-1]["seq"] + 1) if rows else 1
    append_fsync(WAL, {**payload, "seq": seq, "at": now_s(), "op": op})   # fsynced BEFORE the change it describes
    return seq


def wal_pending(after_seq: int) -> list:
    """WAL 'cycle' entries after the last flushed seq that never got a matching 'done'/'abort' (ref=seq)."""
    rows = _wal_rows()
    done_refs = {r.get("ref") for r in rows if r.get("op") in ("done", "abort")}
    return [r for r in rows if r.get("op") == "cycle" and r["seq"] >= after_seq and r["seq"] not in done_refs]


# ---------------------------------------------------------------- state / heartbeat / pids
def load_state() -> dict:
    return read_json(STATE_FILE, {}) or {}


def flush_state(state: dict) -> None:
    state["flushed_at"] = now_s()
    write_json(STATE_FILE, state)


def heartbeat(state: dict) -> None:
    write_json(HEARTBEAT, {"pid": os.getpid(), "at": time.time(), "at_s": now_s(), "last_sha": state.get("last_sha"),
                           "last_cycle": state.get("last_cycle")})


def read_heartbeat():
    return read_json(HEARTBEAT, None)


def write_pid(p: Path) -> None:
    atomic_write(p, str(os.getpid()).encode())


def read_pid(p: Path):
    try:
        return int(Path(p).read_text().strip())
    except Exception:
        return None


def proc_state(pid) -> str | None:
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].split()[0]
    except Exception:
        return None
