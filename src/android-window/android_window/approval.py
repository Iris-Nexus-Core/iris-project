"""Per-call approval for mutating hooks.

A grant is bound to one request id, one hook and the exact arguments (by
hash). It is single-use and expires. It is issued by a named approver (today
only "drayden"). The window consumes it on dispatch; reusing it, or using it
for different arguments, is refused. There are no standing approvals.

How Drayden actually says yes (in chat, on a call, by a button) is an open
question; this class only records and checks the yes.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from typing import Callable

APPROVERS = ("drayden",)


def args_hash(hook: str, args: dict) -> str:
    return hashlib.sha256(json.dumps([hook, args], sort_keys=True).encode()).hexdigest()


@dataclass
class Grant:
    grant_id: str
    request_id: str
    hook: str
    args_hash: str
    approver: str
    expires_at: float
    used: bool = False


class ApprovalBook:
    def __init__(self, clock: Callable[[], float] = time.time, ttl_s: float = 300.0):
        self.clock, self.ttl_s = clock, ttl_s
        self._grants: dict[str, Grant] = {}

    def grant(self, request_id: str, hook: str, args: dict, approver: str) -> str:
        if approver not in APPROVERS:
            raise PermissionError(f"{approver!r} cannot approve changes on the phone")
        gid = "apv-" + secrets.token_hex(8)
        self._grants[gid] = Grant(gid, request_id, hook, args_hash(hook, args), approver,
                                  self.clock() + self.ttl_s)
        return gid

    def consume(self, grant_id: str | None, request_id: str, hook: str, args: dict) -> Grant:
        g = self._grants.get(grant_id or "")
        if g is None:
            raise LookupError("no such approval")
        if g.used:
            raise LookupError("approval already used")
        if self.clock() > g.expires_at:
            raise LookupError("approval expired")
        if (g.request_id, g.hook, g.args_hash) != (request_id, hook, args_hash(hook, args)):
            raise LookupError("approval was for a different request, hook or arguments")
        g.used = True
        return g
