"""Built-in logging: append-only JSON Lines files, local only.

Each entry carries the SHA-256 of the previous line ("prev"), so any later
edit, deletion or reordering is detectable with verify_chain(). Files are only
ever opened in append mode by this module.
"""
import hashlib
import json
from pathlib import Path

from .clock import Clock

GENESIS = "0" * 64

EVENT_KINDS = {"win", "miss", "fault", "stall", "denied", "note"}
SEVERITIES = {"info", "minor", "major", "critical"}


def _hash(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


class AppendOnlyLog:
    def __init__(self, path, clock: Clock | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or Clock()

    def _last_hash(self) -> str:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return GENESIS
        with self.path.open("rb") as f:
            lines = f.read().splitlines()
        return _hash(lines[-1].decode("utf-8")) if lines else GENESIS

    def append(self, record: dict) -> dict:
        entry = {"ts": self.clock.now().isoformat(timespec="seconds"), **record,
                 "prev": self._last_hash()}
        line = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        return entry

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def verify_chain(self) -> bool:
        if not self.path.exists():
            return True
        prev = GENESIS
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if json.loads(line).get("prev") != prev:
                return False
            prev = _hash(line)
        return True


class TurnLog(AppendOnlyLog):
    """One entry per turn: inbound text, clip reference, decision, result, verification."""


class EventLog(AppendOnlyLog):
    """Wins and misses style events."""

    def event(self, kind: str, note: str, severity: str = "info", **extra) -> dict:
        if kind not in EVENT_KINDS:
            raise ValueError(f"unknown event kind {kind!r}")
        if severity not in SEVERITIES:
            raise ValueError(f"unknown severity {severity!r}")
        return self.append({"kind": kind, "severity": severity, "note": note, **extra})
