"""The window: ties channel, hook registry, approvals and audit together.

`Window.call(request)` is the one entry point. In order it:
1. validates the envelope (protocol.py), including "no credentials";
2. checks the session and sequence number (no replays, no out-of-order);
3. looks up the hook and cleans its arguments;
4. for a mutating hook, requires an Iris provenance AND a single-use
   approval bound to this exact request;
5. makes sure the channel is open (opening or reopening with backoff);
6. runs the hook's commands, retrying once after a reopen if the link
   dropped mid-call (read hooks only; a mutating hook is never re-sent
   automatically, because it may already have run);
7. parses the output and returns a Result envelope;
8. writes one audit line for every outcome, allowed or refused.

Session context ("state carried by the protocol"): everything the window
needs to continue lives in a small JSON session record (session id, next
sequence number, device key, place label, last readings). `export_session()`
and `Window.resume()` move that record to another controller host. What does
NOT move is the ADB authorization: each host has its own adb key, and the
phone must be told to trust each host by a person tapping Allow.

Device context (wish list item 2) is not built. Its plug-in point is
`on_open`: a list of callables run after the channel opens, empty by default.
"""
from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timezone
from typing import Callable

from .approval import ApprovalBook
from .audit import AuditLog
from .channel import ChannelManager
from .hooks import HookRegistry
from .protocol import ProtocolError, Request, Result, Provenance
from .transport import TransportError

READING_HOOKS_CACHED = {"battery", "memory", "storage"}


def _iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def new_device_key() -> str:
    """Random local label for the phone; never derived from a serial."""
    return "dev-" + secrets.token_hex(6)


class Window:
    def __init__(self, channel: ChannelManager, registry: HookRegistry, audit: AuditLog,
                 approvals: ApprovalBook | None = None, device_key: str | None = None,
                 place: str = "android-phone", session: dict | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.channel, self.registry, self.audit = channel, registry, audit
        self.approvals = approvals or ApprovalBook()
        self.clock = clock
        self.on_open: list[Callable[["Window"], None]] = []   # wish list item 2 plugs in here
        if session:
            self.session = dict(session)
        else:
            self.session = {"session": secrets.token_hex(8), "next_seq": 1,
                            "device": device_key or new_device_key(), "place": place,
                            "last": {}}
        channel._event = lambda kind, data: self.audit.append(
            kind, {"session": self.session["session"], "device": self.session["device"], **data})

    # -- session portability -------------------------------------------------
    def export_session(self) -> str:
        return json.dumps(self.session, sort_keys=True)

    @classmethod
    def resume(cls, session_json: str, channel, registry, audit, approvals=None):
        s = json.loads(session_json)
        for k in ("session", "next_seq", "device", "place", "last"):
            if k not in s:
                raise ValueError(f"session record missing {k!r}")
        w = cls(channel, registry, audit, approvals, session=s)
        w.audit.append("session_resumed", {"session": s["session"], "device": s["device"],
                                           "next_seq": s["next_seq"]})
        return w

    def new_request(self, hook: str, args: dict | None, provenance: Provenance,
                    timeout_s: float = 15.0) -> Request:
        return Request(hook=hook, args=dict(args or {}), provenance=provenance,
                       session=self.session["session"], seq=self.session["next_seq"],
                       timeout_s=timeout_s)

    # -- dispatch --------------------------------------------------------------
    def _result(self, req, started, t0, ok, result=None, error=None) -> Result:
        return Result(id=req.id, session=req.session, seq=req.seq, hook=req.hook, ok=ok,
                      device=self.session["device"], started_at=started, finished_at=_iso(),
                      duration_ms=int((self.clock() - t0) * 1000), result=result, error=error)

    def _audit(self, req: Request, res: Result, tier: str | None) -> None:
        self.audit.append("hook_call", {
            "id": req.id, "session": req.session, "seq": req.seq, "hook": req.hook,
            "tier": tier, "args": req.args, "provenance": req.provenance.__dict__,
            "approved_by": getattr(req, "_approved_by", None),
            "ok": res.ok, "error": res.error, "device": res.device,
            "duration_ms": res.duration_ms})

    def call(self, req: Request) -> Result:
        started, t0, tier = _iso(), self.clock(), None
        try:
            req.validate()
            if req.session != self.session["session"]:
                raise ProtocolError("bad_envelope", "request is for a different session")
            if req.seq != self.session["next_seq"]:
                raise ProtocolError("bad_envelope",
                                    f"expected seq {self.session['next_seq']}, got {req.seq}")
            self.session["next_seq"] += 1
            hook = self.registry.get(req.hook)
            tier = hook.tier
            args = hook.check_args(req.args)
            if hook.tier == "mutate":
                if req.provenance.instance_class != "iris":
                    raise ProtocolError("not_permitted",
                                        "only an Iris instance may run a mutating hook")
                if not req.approval:
                    raise ProtocolError("approval_required",
                                        f"{hook.name} changes the phone; it needs Drayden's "
                                        "approval for this exact call")
                try:
                    g = self.approvals.consume(req.approval, req.id, hook.name, req.args)
                except LookupError as e:
                    raise ProtocolError("approval_invalid", str(e)) from None
                req._approved_by = g.approver
            outs = self._run(hook, args, req.timeout_s)
            result = hook.parse(outs, args)
            if hook.name in READING_HOOKS_CACHED:
                self.session["last"][hook.name] = {"at": _iso(), **result}
            res = self._result(req, started, t0, True, result=result)
        except ProtocolError as e:
            res = self._result(req, started, t0, False, error={"code": e.code, "message": str(e)})
        self._audit(req, res, tier)
        return res

    def _run(self, hook, args, timeout_s) -> list[str]:
        attempts = 2 if hook.tier == "read" else 1
        for attempt in range(1, attempts + 1):
            was_open = self.channel.status.state == "open"
            state = self.channel.ensure_open()
            if state != "open":
                raise ProtocolError("channel_down", self.channel.status.message or state)
            if not was_open:
                for fn in self.on_open:
                    fn(self)
            outs = []
            try:
                for argv in hook.commands(args):
                    rc, out, err = self.channel.t.shell(argv, timeout_s)
                    if rc != 0:
                        raise ProtocolError("device_error",
                                            f"exit {rc}: {err.strip()[:200]}")
                    outs.append(out)
                return outs
            except TimeoutError:
                raise ProtocolError("timeout", f"{hook.name} took longer than {timeout_s}s")
            except TransportError:
                if hook.tier == "mutate":
                    self.channel.mark_dropped()
                    raise ProtocolError("channel_down",
                                        "the link dropped during a change; it was not re-sent "
                                        "automatically. Check the phone's state before retrying.")
                if self.channel.mark_dropped() != "open" or attempt == attempts:
                    raise ProtocolError("channel_down", self.channel.status.message
                                        or "link dropped")
        raise ProtocolError("channel_down", "link dropped")
