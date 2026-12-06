"""F2 hash-chained record and F6 action trace with reasons, Iris side.

Reuses base_agent_beta.logs.ChainLog and base_agent_beta.store.UserStore by import, unchanged:
append-only records, each linked to the previous by sha256, a head file so a cut-off tail shows,
and verify() that reports edits, deletions, insertions, reordering and truncation.

Iris use: every action she takes (tool call, file write, job started, claim made) gets one
record with a reason, and an outcome record that links back to it (`trace`). Records carry
paths, sizes and hashes, never file contents, and never secrets (a key-like value is refused).
Staging: the default root is jobs/iris-integration/reports/action_record, not ai-memory.
"""
import hashlib
import re
from pathlib import Path

from ._base import ChainLog, Clock, UserStore, HERE

SECRET = re.compile(r"(?i)(api[_-]?key|secret|password|token)\s*[:=]|\bxai-[A-Za-z0-9]{10,}|\bsk-[A-Za-z0-9]{10,}")
OUTCOMES = ("ok", "failed", "stub", "refused", "unverified")


class ActionRecord:
    def __init__(self, base: Path | str | None = None, clock: Clock | None = None, name: str = "actions.jsonl"):
        self.store = UserStore(Path(base or HERE / "reports" / "action_record"), "iris")
        self.chain = ChainLog(self.store, name, clock)

    def _clean(self, data: dict) -> dict:
        for k, v in data.items():
            if isinstance(v, str) and SECRET.search(v):
                raise ValueError(f"field {k!r} looks like it holds a secret; not recorded")
        return data

    def act(self, kind: str, target: str, reason: str, **data) -> dict:
        """Record that an action started, with why."""
        return self.chain.append("action", reason, kind=kind, target=target, **self._clean(data))

    def outcome(self, action_rec: dict, outcome: str, reason: str, verified: bool = False, **data) -> dict:
        """Record the result, linked to the action. 'ok' needs verified=True (base rule: no unverified success)."""
        if outcome not in OUTCOMES:
            raise ValueError(outcome)
        if outcome == "ok" and not verified:
            outcome, reason = "unverified", reason + " (no verify passed; not recorded as ok)"
        return self.chain.append("outcome", reason, of_seq=action_rec["seq"], of_h=action_rec["h"],
                                 outcome=outcome, verified=verified, **self._clean(data))

    def file_fact(self, path) -> dict:
        p = Path(path)
        if not p.exists():
            return {"path": str(p), "exists": False}
        b = p.read_bytes()
        return {"path": str(p), "exists": True, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}

    def trace(self, seq: int) -> list[dict]:
        recs = self.chain.records()
        root = next((r for r in recs if r.get("seq") == seq), None)
        return [root] + [r for r in recs if r.get("of_seq") == seq] if root else []

    def open_actions(self) -> list[dict]:
        recs = self.chain.records()
        done = {r.get("of_seq") for r in recs if r.get("action") == "outcome"}
        return [r for r in recs if r.get("action") == "action" and r["seq"] not in done]

    def verify(self):
        return self.chain.verify()
