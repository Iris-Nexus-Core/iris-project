"""Channel manager: open, health-check, detect a drop, reopen with backoff.

Defined terms
- Channel: the live link from the controller host to adbd on the phone.
- Health check: a round trip of `echo __pw_ok__`. If the text comes back, the
  channel is open. It is run before a hook when the last check is stale, and
  whenever the controller calls `heartbeat()`.
- Reopen: try the endpoints again in order (USB, then wireless), waiting
  longer after each failed round (exponential backoff with jitter, capped).
- Needs a person: states the code cannot fix by retrying, such as
  "unauthorized" (tap Allow on the phone) or "needs_pairing" (pair from
  Settings > Developer options > Wireless debugging). The manager stops
  retrying and says so in plain words.

There is no background thread and no timer here. The controller decides when
to call `heartbeat()` or `ensure_open()`. The clock and sleep are injected so
tests run instantly.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Callable

from .transport import Endpoint, Transport, TransportError

HEALTH_CMD = ["echo", "__pw_ok__"]
HUMAN_STATES = {
    "unauthorized": "The phone is asking to allow this computer. Someone needs to tap "
                    "Allow (with 'Always allow from this computer' ticked) on the phone.",
    "needs_pairing": "Wireless debugging needs pairing. On the phone: Settings, Developer "
                     "options, Wireless debugging, Pair device with pairing code. The code "
                     "is typed on the controller by a person, never sent through the channel.",
}


@dataclass
class BackoffPolicy:
    base_s: float = 1.0
    factor: float = 2.0
    cap_s: float = 60.0
    jitter: float = 0.2          # +/- 20 percent
    max_rounds: int = 8          # then give up and report "down"

    def delay(self, round_no: int, rng: random.Random) -> float:
        d = min(self.cap_s, self.base_s * (self.factor ** max(0, round_no - 1)))
        return max(0.0, d * (1 + rng.uniform(-self.jitter, self.jitter)))


@dataclass
class ChannelStatus:
    state: str = "closed"          # closed | open | reopening | needs_person | down
    endpoint: str | None = None    # label only (never a serial)
    last_ok: float | None = None
    opened_count: int = 0
    drops: int = 0
    message: str = ""
    history: list = field(default_factory=list)


class ChannelManager:
    def __init__(self, transport: Transport, endpoints: list[Endpoint],
                 policy: BackoffPolicy | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 stale_after_s: float = 20.0,
                 on_event: Callable[[str, dict], None] | None = None,
                 seed: int | None = None):
        if not endpoints:
            raise ValueError("at least one endpoint is required")
        self.t = transport
        self.endpoints = list(endpoints)
        self.policy = policy or BackoffPolicy()
        self.clock, self.sleep = clock, sleep
        self.stale_after_s = stale_after_s
        self.status = ChannelStatus()
        self._event = on_event or (lambda kind, data: None)
        self._rng = random.Random(seed)

    # -- opening ------------------------------------------------------------
    def _try_endpoints_once(self) -> str:
        """One pass over the endpoints. Returns 'open', a human state, or 'absent'."""
        human = None
        for ep in self.endpoints:
            try:
                state = self.t.connect(ep)
            except TransportError:
                state = "absent"
            self.status.history.append((ep.label(), state))
            if state == "device" and self._probe():
                self.status.state, self.status.endpoint = "open", ep.label()
                self.status.opened_count += 1
                self.status.message = ""
                self._event("channel_open", {"endpoint": ep.label()})
                return "open"
            if state in HUMAN_STATES and human is None:
                human = state
        return human or "absent"

    def open(self) -> str:
        outcome = self._try_endpoints_once()
        if outcome == "open":
            return "open"
        return self._settle_failure(outcome)

    def reopen(self) -> str:
        """Reconnect with exponential backoff. Stops early if a person is needed."""
        self.status.state = "reopening"
        self._event("channel_reopening", {})
        for rnd in range(1, self.policy.max_rounds + 1):
            outcome = self._try_endpoints_once()
            if outcome == "open":
                return "open"
            if outcome in HUMAN_STATES:
                return self._settle_failure(outcome)
            if rnd < self.policy.max_rounds:
                self.sleep(self.policy.delay(rnd, self._rng))
        return self._settle_failure("absent")

    def _settle_failure(self, outcome: str) -> str:
        if outcome in HUMAN_STATES:
            self.status.state, self.status.message = "needs_person", HUMAN_STATES[outcome]
        else:
            self.status.state = "down"
            self.status.message = ("The phone is not reachable on any endpoint. Check the "
                                   "cable, or that wireless debugging is on and both are on "
                                   "the same Wi-Fi.")
        self._event("channel_" + self.status.state, {"reason": outcome})
        return self.status.state

    # -- health ---------------------------------------------------------------
    def _probe(self) -> bool:
        try:
            rc, out, _ = self.t.shell(HEALTH_CMD, timeout_s=5)
        except (TransportError, TimeoutError):
            return False
        ok = rc == 0 and out.strip() == "__pw_ok__"
        if ok:
            self.status.last_ok = self.clock()
        return ok

    def heartbeat(self) -> str:
        """One health check. On failure, record a drop and reopen."""
        if self.status.state != "open":
            return self.status.state
        if self._probe():
            return "open"
        self.status.drops += 1
        self._event("channel_drop", {"endpoint": self.status.endpoint})
        return self.reopen()

    def ensure_open(self) -> str:
        """Called before every hook. Opens if closed, re-checks if stale."""
        if self.status.state in ("closed", "down", "needs_person"):
            return self.open() if self.status.state == "closed" else self.reopen()
        if self.status.last_ok is None or self.clock() - self.status.last_ok > self.stale_after_s:
            return self.heartbeat()
        return "open"

    def mark_dropped(self) -> str:
        """A hook call hit a transport error mid-flight."""
        self.status.drops += 1
        self._event("channel_drop", {"endpoint": self.status.endpoint})
        return self.reopen()

    def close(self) -> None:
        self.t.disconnect()
        self.status.state, self.status.endpoint = "closed", None
        self._event("channel_closed", {})
