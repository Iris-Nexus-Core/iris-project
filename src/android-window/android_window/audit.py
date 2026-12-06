"""Append-only, hash-chained audit log (JSON Lines).

Every channel event and every hook call (allowed or refused) is one line.
Each line carries `prev` (the hash of the line before) and `hash` (of itself),
so an edited, removed or reordered line shows up in `verify()`. `written_at`
is set by the log, never by the caller, and a clock that runs backwards
refuses the write (never backdate). The log never stores raw device output,
serials or anything credential-shaped.

This mirrors the idea of jobs/multi-instance/chainlog.py but is a separate
file, so that job stays untouched.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Callable

from .protocol import refuse_credentials

GENESIS = "0" * 64


class AuditError(RuntimeError):
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


class AuditLog:
    def __init__(self, path: str, now: Callable[[], str] = _now_iso):
        self.path = path
        self.now = now
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._last_hash, self._last_time = GENESIS, ""
        if os.path.exists(path):
            ok, problem = self.verify()
            if not ok:
                raise AuditError(f"existing audit log is damaged: {problem}")
            lines = self.read()
            if lines:
                self._last_hash, self._last_time = lines[-1]["hash"], lines[-1]["written_at"]

    @staticmethod
    def _digest(entry: dict) -> str:
        body = {k: v for k, v in entry.items() if k != "hash"}
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    def append(self, kind: str, data: dict) -> dict:
        refuse_credentials(data)
        ts = self.now()
        if self._last_time and ts < self._last_time:
            raise AuditError("clock went backwards; refusing to backdate the audit log")
        entry = {"kind": kind, "data": data, "written_at": ts, "prev": self._last_hash}
        entry["hash"] = self._digest(entry)
        # O_APPEND: the file is only ever appended to.
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, (json.dumps(entry, sort_keys=True) + "\n").encode())
        finally:
            os.close(fd)
        self._last_hash, self._last_time = entry["hash"], ts
        return entry

    def read(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        with open(self.path) as f:
            return [json.loads(line) for line in f if line.strip()]

    def verify(self) -> tuple[bool, str]:
        prev = GENESIS
        try:
            lines = self.read()
        except json.JSONDecodeError as e:
            return False, f"unreadable line: {e}"
        for i, e in enumerate(lines, 1):
            if e.get("prev") != prev:
                return False, f"line {i}: chain broken (removed or reordered line)"
            if self._digest(e) != e.get("hash"):
                return False, f"line {i}: content changed after writing"
            prev = e["hash"]
        return True, ""
