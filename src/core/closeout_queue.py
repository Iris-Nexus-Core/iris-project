#!/usr/bin/env python3
"""Deferred close-out queue (two-stage close-out; Drayden, live call 77659293, 2026-11-28 9:11 PM MST, t3153u).

Stage 1 (core/closeout.py run) does only the critical path at hang-up. The six habit-only logging steps (addenda, wins,
journal, observations, epicenter re-check; overflow stays on the critical path, see closeout.py) are data-gathering
instruments, not cleanup, so they go to this on-disk queue and drain later with no urgency.

File: <root>/jobs/closeout-driver/queue/deferred.jsonl. Append-only JSON lines, never rewritten:
  {"op": "enqueue", "id": "<call8>:<step>:<notes sha12>", "seq": n, "call8", "step", "section_text", ...}
  {"op": "attempt", "id", "at", "target", "block_sha256", "block"}   exact bytes about to be appended (written first)
  {"op": "done",    "id", "at", "result"}
  {"op": "fail",    "id", "at", "error"}                              the item stays queued
State is the replay of those rows. Pending = enqueued and not done, ordered oldest first (fewest failures first, so one
item that keeps failing cannot starve the rest). Enqueue is idempotent (same id twice is a no-op). An interrupted
attempt is detected on retry: if the exact attempted block is already in the target file, the item is marked done
without writing again. Locks (fcntl, released automatically if a process dies):
  queue/.queue.lock  short, around every read-modify-append of the queue file
  queue/.write.lock  held by a stage-1 run for its whole critical path, and by a drain only around each short write,
                     so drain writes never interleave with a close-out and never delay it by more than one append
  queue/.drain.lock  one drain at a time (a second drain exits at once)
"""
from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

QUEUE_REL = Path("jobs") / "closeout-driver" / "queue"
DEFERRED_STEPS = ("addenda", "wins", "journal", "observations", "epicenter")


def qdir(root: Path) -> Path:
    return Path(os.environ.get("CLOSEOUT_QUEUE_DIR") or (Path(root) / QUEUE_REL))


def qfile(root: Path) -> Path:
    return qdir(root) / "deferred.jsonl"


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


@contextmanager
def lock(root: Path, name: str, blocking=True, timeout=None):
    """Yields True when the lock is held, False when it could not be had (non-blocking or timed out)."""
    d = qdir(root)
    d.mkdir(parents=True, exist_ok=True)
    fd = os.open(d / f".{name}.lock", os.O_RDWR | os.O_CREAT, 0o644)
    got = False
    try:
        if blocking and timeout is None:
            fcntl.flock(fd, fcntl.LOCK_EX)
            got = True
        else:
            end = time.monotonic() + (timeout or 0)
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    got = True
                    break
                except BlockingIOError:
                    if not blocking or time.monotonic() >= end:
                        break
                    time.sleep(0.02)
        yield got
    finally:
        if got:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def rows(root: Path):
    p = qfile(root)
    out = []
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # a torn last line from a crash is ignored, never rewritten
    return out


def _append_row(root: Path, row: dict):
    p = qfile(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    with open(p, "ab") as f:
        if f.tell() > 0:  # a crash may have left a torn line without its newline; start ours on a fresh line
            with open(p, "rb") as r:
                r.seek(-1, os.SEEK_END)
                if r.read(1) != b"\n":
                    data = b"\n" + data
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def state(root: Path):
    """{id: item} with item = enqueue row + done/failures/attempts/last_error."""
    items = {}
    for r in rows(root):
        i = r.get("id")
        if r.get("op") == "enqueue" and i not in items:
            items[i] = dict(r, done=False, failures=0, attempts=[], last_error=None, result=None)
        elif i in items:
            it = items[i]
            if r.get("op") == "done":
                it["done"], it["result"], it["done_at"] = True, r.get("result"), r.get("at")
            elif r.get("op") == "fail":
                it["failures"] += 1
                it["last_error"] = r.get("error")
            elif r.get("op") == "attempt":
                it["attempts"].append(r)
    return items


def enqueue(root: Path, item: dict) -> bool:
    """Append an enqueue row unless the id is already queued (idempotent). Returns True when a row was written."""
    with lock(root, "queue"):
        st = state(root)
        if item["id"] in st:
            return False
        seq = 1 + max((it.get("seq", 0) for it in st.values()), default=0)
        _append_row(root, dict(item, op="enqueue", seq=seq, enqueued_at=_now()))
        return True


def mark(root: Path, item_id: str, op: str, **kw):
    assert op in ("attempt", "done", "fail")
    with lock(root, "queue"):
        _append_row(root, dict(kw, op=op, id=item_id, at=_now()))


def pending(root: Path, call8: str | None = None):
    """Pending items, oldest first; an item that has failed before goes behind items that have not."""
    items = [it for it in state(root).values() if not it["done"] and (call8 is None or it.get("call8") == call8)]
    return sorted(items, key=lambda it: (it["failures"], it.get("seq", 0)))


def summary(root: Path):
    st = state(root)
    pend = [it for it in st.values() if not it["done"]]
    return {"queue": str(qfile(root)), "items": len(st), "pending": len(pend),
            "failing": sum(1 for it in pend if it["failures"]),
            "pending_ids": [it["id"] for it in sorted(pend, key=lambda it: (it["failures"], it.get("seq", 0)))]}
