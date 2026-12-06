"""Command and result protocol: one JSON envelope per hook call.

Request envelope fields:
  v           protocol version (1)
  id          unique request id (random hex), also the approval binding
  session     session id this call belongs to
  seq         sequence number inside the session (strictly increasing)
  hook        registered hook name
  args        dict of plain JSON values, validated by the hook
  timeout_s   how long the controller waits for the device
  provenance  who asked: instance_id, instance_class, host, launcher
  approval    (mutating hooks only) a single-use approval token

Result envelope fields:
  v, id, session, seq, hook   echoed from the request
  ok          true or false
  result      parsed hook output (when ok)
  error       {"code": ..., "message": ...} (when not ok)
  device      device key (random local label, never a serial)
  started_at, finished_at, duration_ms
"""
from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field, asdict
from typing import Any

PROTOCOL_VERSION = 1
INSTANCE_CLASSES = ("iris", "seeded", "shell", "test")
MAX_TIMEOUT_S = 120.0
DEFAULT_TIMEOUT_S = 15.0

# Keys that must never appear anywhere in an envelope. No credentials ride the
# channel: if a step needs a password, PIN or code, a person types it on the
# phone itself.
CREDENTIAL_KEYS = {"password", "passwd", "pass", "pin", "passcode", "otp", "auth_code", "verification_code",
                   "token", "secret", "api_key", "apikey", "private_key", "adbkey", "cookie",
                   "session_cookie", "credential", "credentials", "ssn",
                   "account_number", "card", "cvv", "pairing_code"}

ERROR_CODES = ("bad_envelope", "unknown_hook", "bad_args", "approval_required",
               "approval_invalid", "not_permitted", "channel_down", "timeout",
               "device_error", "parse_error")


class ProtocolError(ValueError):
    def __init__(self, code: str, message: str):
        assert code in ERROR_CODES, code
        super().__init__(message)
        self.code = code


def new_id() -> str:
    return secrets.token_hex(8)


def _walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k), f"{path}.{k}"
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


def refuse_credentials(obj: Any) -> None:
    for k, p in _walk(obj):
        if k.lower() in CREDENTIAL_KEYS:
            raise ProtocolError("bad_envelope",
                                f"field {p!r} looks like a credential; credentials never "
                                "travel through the channel")


@dataclass(frozen=True)
class Provenance:
    instance_id: str
    instance_class: str
    host: str          # a place label such as "home-office-pc" or "box"; never a hostname
    launcher: str

    def validate(self) -> None:
        if self.instance_class not in INSTANCE_CLASSES:
            raise ProtocolError("bad_envelope", f"unknown instance class {self.instance_class!r}")
        for name in ("instance_id", "host", "launcher"):
            val = getattr(self, name)
            if not isinstance(val, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", val):
                raise ProtocolError("bad_envelope", f"provenance.{name} must be a short label")


@dataclass
class Request:
    hook: str
    args: dict
    provenance: Provenance
    session: str
    seq: int
    timeout_s: float = DEFAULT_TIMEOUT_S
    approval: str | None = None
    id: str = field(default_factory=new_id)
    v: int = PROTOCOL_VERSION

    def validate(self) -> None:
        if self.v != PROTOCOL_VERSION:
            raise ProtocolError("bad_envelope", f"unsupported protocol version {self.v}")
        if not re.fullmatch(r"[0-9a-f]{16}", self.id or ""):
            raise ProtocolError("bad_envelope", "id must be 16 hex characters")
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,40}", self.hook or ""):
            raise ProtocolError("bad_envelope", "hook name is malformed")
        if not isinstance(self.args, dict):
            raise ProtocolError("bad_envelope", "args must be an object")
        if not isinstance(self.seq, int) or self.seq < 1:
            raise ProtocolError("bad_envelope", "seq must be a positive integer")
        if not (0 < float(self.timeout_s) <= MAX_TIMEOUT_S):
            raise ProtocolError("bad_envelope", f"timeout_s must be in (0, {MAX_TIMEOUT_S}]")
        self.provenance.validate()
        refuse_credentials(self.args)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["provenance"] = asdict(self.provenance)
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "Request":
        try:
            d = json.loads(text)
            prov = Provenance(**d.pop("provenance"))
            req = cls(provenance=prov, **d)
        except (TypeError, KeyError, json.JSONDecodeError) as e:
            raise ProtocolError("bad_envelope", f"cannot parse request: {e}") from None
        req.validate()
        return req


@dataclass
class Result:
    id: str
    session: str
    seq: int
    hook: str
    ok: bool
    device: str | None
    started_at: str
    finished_at: str
    duration_ms: int
    result: Any = None
    error: dict | None = None
    v: int = PROTOCOL_VERSION

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)
