"""Shared paths and durable-write helpers for the thread holder demon. Writes only under this folder."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

HOME = Path(os.environ.get("TH_HOME") or Path(__file__).resolve().parent)   # TH_HOME: sandbox override for tests only
IRIS = Path("/workspace/iris")
VO = IRIS / "jobs" / "voice-ownership"
CHAIN = VO / "api_loop_state" / "awareness_chain.json"           # READ-ONLY
CHAIN_LOG = VO / "api_loop_state" / "awareness_core_chat.jsonl"  # READ-ONLY
EPICENTER = IRIS / "ai-memory" / "hot" / "epicenter.md"          # READ-ONLY
CHAT_ARCHIVE = IRIS / "ai-memory" / "chat_archive"               # READ-ONLY
CAPTURE = Path(os.environ.get("TH_CAPTURE") or "/workspace/voice-monitor/live-capture")  # READ-ONLY (voice_monitor.py)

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
# live intake (Dec 5, 2026, ~5:45 PM MST; Drayden's go on app call b889e97c)
INTAKE_CURSOR = STATE / "intake_cursor.json"
QUARANTINE = STATE / "quarantine.jsonl"
TAP_SPOOL = STATE / "tap_spool.jsonl"           # written only by tap.py add (flock); read by the demon
ALIASES = WARM_DIR / "aliases.json"             # alias hook: alias key -> landed key (no supersede logic active)
RECONCILE = WARM_DIR / "reconcile"
# call-files supersede (Dec 5, 2026 ~6:35 PM MST; Drayden's go on call 88d947f4)
VOICE_CALLS = Path(os.environ.get("TH_VOICE_CALLS") or
                   "/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls")  # READ-ONLY (app writes it)
CALLFILE_INBOX = HOME / "callfiles-inbox"        # READ-ONLY to the demon: official-format records Iris copies in herself
CALLFILES_STATE = STATE / "callfiles.json"       # per-call processing record (landed, superseded, unmatched)
SUPERSEDES = WARM_DIR / "supersedes.json"        # relay key -> literal keys that supersede it (append-only record)
LOG = LOGS / "thread_holder.log.jsonl"
MIRROR = HOME / "mirror-stage"
for _d in (STATE, WARM_DIR, LOGS, MIRROR, RECONCILE, CALLFILE_INBOX):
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


def append_lines_fsync(p: Path, objs: list) -> int:
    """Append several JSON lines in one write + one fsync. Returns bytes written."""
    p = _check(p)
    data = "".join(json.dumps(o, ensure_ascii=False, default=str) + "\n" for o in objs).encode("utf-8")
    with open(p, "ab") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    return len(data)


def truncate_fsync(p: Path, size: int) -> None:
    p = _check(p)
    with open(p, "r+b") as f:
        f.truncate(size)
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


def _wal_last_seq() -> int:
    if not WAL.exists() or WAL.stat().st_size == 0:
        return 0
    with open(WAL, "rb") as f:
        f.seek(0, 2)
        end = f.tell()
        f.seek(max(0, end - 65536))
        tail = f.read().decode("utf-8", errors="replace").splitlines()
    for line in reversed(tail):
        try:
            return int(json.loads(line)["seq"])
        except Exception:
            continue
    rows = _wal_rows()
    return rows[-1]["seq"] if rows else 0


def wal_append(op: str, payload: dict) -> int:
    seq = _wal_last_seq() + 1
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


def wal_unfinished(ops: tuple) -> list:
    """WAL entries of the given ops that never got a matching 'done'/'abort' (ref=seq)."""
    rows = _wal_rows()
    done_refs = {r.get("ref") for r in rows if r.get("op") in ("done", "abort")}
    return [r for r in rows if r.get("op") in ops and r["seq"] not in done_refs]


def heartbeat(state: dict) -> None:
    it = state.get("intake") or {}
    write_json(HEARTBEAT, {"pid": os.getpid(), "at": time.time(), "at_s": now_s(), "last_sha": state.get("last_sha"),
                           "last_cycle": state.get("last_cycle"),
                           "intake": {"status": it.get("status"), "landed_total": it.get("landed_total"),
                                      "last_landed_at": it.get("last_landed_at"), "held": it.get("held")}})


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
