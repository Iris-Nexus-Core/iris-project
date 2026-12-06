"""Append-only, hash-chained event logs (PROTOTYPE, not deployed).

Used for everything that is not a memory record: the instance registry, merge
control (requests, holds, refusals), Iris's settlements and device profiles.
Same rules as the foundation store: the time is the log's clock at writing,
a clock that runs backwards refuses the write, nothing rewrites a line, and an
edited, removed or reordered line breaks the chain and is reported.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from _foundation import pv

RESERVED = ("seq", "at", "prev", "entry_id", "type")


class ChainLogError(ValueError):
    pass


def verify(path) -> tuple[dict, list[dict], list[str]]:
    lines = Path(path).read_text().splitlines()
    if not lines:
        raise ChainLogError(f"{path}: empty log")
    header = json.loads(lines[0])
    if header.get("type") != "chainlog_header":
        raise ChainLogError(f"{path}: first line is not a chainlog header")
    prev, last_at, seq = pv._sha(header), pv._parse(header["created_at"]), 0
    entries, problems = [], []
    for n, line in enumerate(lines[1:], start=2):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"line {n}: torn or unreadable, skipped")
            continue
        body = {k: v for k, v in e.items() if k != "entry_id"}
        if e.get("entry_id") != "e-" + pv._sha(body)[:16]:
            problems.append(f"line {n}: entry_id does not match content (edited?)")
            break
        if e.get("prev") != prev:
            problems.append(f"line {n}: chain break (line removed or reordered)")
            break
        t = pv._parse(e["at"])
        if t < last_at:
            problems.append(f"line {n}: time earlier than the line before (backdated)")
            break
        if e.get("seq") != seq + 1:
            problems.append(f"line {n}: seq gap")
            break
        entries.append(e)
        prev, last_at, seq = pv._sha(e), t, e["seq"]
    return header, entries, problems


class ChainLog:
    def __init__(self, path, kind: str, clock: Callable = pv.now_local):
        self.path, self.kind, self.clock = Path(path), kind, clock
        if self.path.exists():
            header, entries, problems = verify(self.path)
            if problems:
                raise ChainLogError(f"{self.path}: " + "; ".join(problems))
            if header["kind"] != kind:
                raise ChainLogError(f"{self.path} is a {header['kind']} log, not {kind}")
            self._prev = pv._sha(entries[-1]) if entries else pv._sha(header)
            self._seq = entries[-1]["seq"] if entries else 0
            self._last = pv._parse(entries[-1]["at"] if entries else header["created_at"])
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            t = clock()
            header = {"type": "chainlog_header", "kind": kind, "created_at": pv._iso(t)}
            with self.path.open("x") as f:
                f.write(json.dumps(header, sort_keys=True) + "\n")
            self._prev, self._seq, self._last = pv._sha(header), 0, t

    def append(self, event: dict) -> dict:
        bad = [k for k in RESERVED if k in event]
        if bad:
            raise ChainLogError(f"caller may not set {bad}; the log sets them")
        t = self.clock()
        if t < self._last:
            raise ChainLogError("clock went backwards; refusing to write rather than backdate")
        e = {"type": self.kind, "seq": self._seq + 1, "at": pv._iso(t),
             "prev": self._prev, **event}
        e["entry_id"] = "e-" + pv._sha(e)[:16]
        with self.path.open("a") as f:
            f.write(json.dumps(e, sort_keys=True) + "\n")
        self._prev, self._seq, self._last = pv._sha(e), e["seq"], t
        return e

    def entries(self) -> list[dict]:
        _, entries, problems = verify(self.path)
        if problems:
            raise ChainLogError(f"{self.path}: " + "; ".join(problems))
        return entries
