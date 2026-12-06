#!/usr/bin/env python3
"""Thinking budget for future model access by the thinking box (Drayden, call 8d6121ae,
2026-11-24 10:51 PM MST). READY BUT UNUSED: nothing calls request() today, and there is no model
client or API code anywhere in the thinking box.

Limits (all hot-reloaded from config/thinking_box.json, block "thinking_box"):
  * model_calls_per_minute (default 2): hard cap over a sliding 60 s window,
  * tokens_per_hour (default 10000): estimated tokens are reserved at request(); record() trues
    them up to the actual count. The hour is the clock hour (MST); it resets at the top of the hour,
  * breaker_reset_minutes (default 10): when either limit is hit, the breaker OPENS and every box
    model call is denied. It closes by itself after that many minutes of quiet. Quiet means no
    attempted calls: an attempt while OPEN is denied AND restarts the quiet timer (so a caller that
    keeps knocking keeps it open). `tbox.py budget breaker reset` closes it by hand.
  * dollars_per_day (default 1.00; Drayden 10:58 PM MST): daily spend cap, MST calendar day. request()
    reserves the estimated cost; record() replaces it with the cost computed from the API's usage
    field. Hitting it trips the breaker like the other limits. The hourly token cap binds first.
API: request(estimated_tokens, estimated_cost=0) -> {"allowed", "reason", "ticket"}; record(actual_tokens, ticket=None);
status(). State lives in state/budget.json, written atomically (temp file, fsync, rename, folder
fsync) under an flock, so a restart does not reset the limits.
"""
import fcntl
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

MST = timezone(timedelta(hours=-7), "MST")
DEFAULTS = {"model_calls_per_minute": 2, "tokens_per_hour": 10000, "breaker_reset_minutes": 10.0, "dollars_per_day": 1.0}
LIMITS = {"model_calls_per_minute": (0, 600), "tokens_per_hour": (0, 10_000_000), "breaker_reset_minutes": (0.1, 1440.0),
          "dollars_per_day": (0.0, 100.0)}
FLOATS = ("breaker_reset_minutes", "dollars_per_day")


def clamp(key, v):
    lo, hi = LIMITS[key]
    v = min(hi, max(lo, float(v)))
    return round(v, 4) if key in FLOATS else int(v)


def limits_from(block):
    out = {}
    for k, d in DEFAULTS.items():
        try:
            out[k] = clamp(k, block.get(k, d))
        except (TypeError, ValueError):
            out[k] = d
    return out


def _day_start(t):
    dt = datetime.fromtimestamp(t, MST)
    return dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _hour_start(t):
    dt = datetime.fromtimestamp(t, MST)
    return dt.replace(minute=0, second=0, microsecond=0).timestamp()


def _fmt(t):
    return datetime.fromtimestamp(t, MST).strftime("%Y-%m-%d %H:%M:%S MST") if t else None


def _fresh():
    return {"version": 1, "calls": [], "hour_start": None, "tokens_used": 0, "tickets": {},
            "breaker": {"open": False, "opened_at": None, "reason": None, "last_attempt": None, "trips": 0},
            "denied": 0, "allowed": 0, "day_start": None, "spent_today": 0.0, "cost_tickets": {}}


def _atomic_write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(obj, indent=1) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    dfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


class Budget:
    """limits_getter() returns the current limits dict (hot reload). clock() returns epoch seconds."""

    def __init__(self, state_path, limits_getter, clock=time.time):
        self.path = Path(state_path)
        self._limits = limits_getter
        self._clock = clock

    # -- persistence
    def _load(self):
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("version") == 1:
                return d
        except (OSError, ValueError):
            pass
        prev = self.path.with_name(self.path.name + ".prev")
        try:
            d = json.loads(prev.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("version") == 1:
                return d
        except (OSError, ValueError):
            pass
        return _fresh()

    def _save(self, st):
        if self.path.exists():
            try:
                old = self.path.read_text(encoding="utf-8")
                json.loads(old)
                _atomic_write(self.path.with_name(self.path.name + ".prev"), json.loads(old))
            except (OSError, ValueError):
                pass
        _atomic_write(self.path, st)

    def _locked(self, fn):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_name(self.path.name + ".lock"), "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            st = self._load()
            out = fn(st)
            self._save(st)
            return out

    # -- rules
    def _roll(self, st, now, lim):
        hs = _hour_start(now)
        if st["hour_start"] != hs:
            st["hour_start"], st["tokens_used"], st["tickets"] = hs, 0, {}
        ds = _day_start(now)
        if st.get("day_start") != ds:
            st["day_start"], st["spent_today"], st["cost_tickets"] = ds, 0.0, {}
        st["calls"] = [t for t in st["calls"] if now - t < 60.0]
        b = st["breaker"]
        if b["open"]:
            quiet_since = max(b["opened_at"] or 0, b["last_attempt"] or 0)
            if now - quiet_since >= lim["breaker_reset_minutes"] * 60.0:
                b.update(open=False, reason=None, closed_at=now, closed_by="auto (quiet)")

    @staticmethod
    def _trip(st, now, reason):
        b = st["breaker"]
        b.update(open=True, opened_at=now, reason=reason, last_attempt=now, trips=b.get("trips", 0) + 1)

    def trip(self, reason):
        """Open the breaker by hand (model timeouts and errors call this)."""
        def go(st):
            self._trip(st, self._clock(), reason)
            return True
        return self._locked(go)

    def request(self, estimated_tokens, estimated_cost=0.0):
        est = max(0, int(estimated_tokens))
        ecost = max(0.0, float(estimated_cost or 0.0))

        def go(st):
            now, lim = self._clock(), self._limits()
            self._roll(st, now, lim)
            b = st["breaker"]
            if b["open"]:
                b["last_attempt"] = now  # an attempt is not quiet: it restarts the reset timer
                st["denied"] += 1
                return {"allowed": False, "reason": f"breaker open ({b['reason']})", "ticket": None}
            if len(st["calls"]) >= lim["model_calls_per_minute"]:
                self._trip(st, now, f"calls per minute limit {lim['model_calls_per_minute']} hit")
                st["denied"] += 1
                return {"allowed": False, "reason": b["reason"], "ticket": None}
            if st["tokens_used"] + est > lim["tokens_per_hour"]:
                self._trip(st, now, f"tokens per hour limit {lim['tokens_per_hour']} hit "
                                    f"({st['tokens_used']} used + {est} requested)")
                st["denied"] += 1
                return {"allowed": False, "reason": b["reason"], "ticket": None}
            spent = st.get("spent_today", 0.0)
            if spent + ecost > lim["dollars_per_day"]:
                self._trip(st, now, f"dollars per day limit ${lim['dollars_per_day']:.2f} hit "
                                    f"(${spent:.4f} spent + ${ecost:.4f} estimated)")
                st["denied"] += 1
                return {"allowed": False, "reason": b["reason"], "ticket": None}
            ticket = uuid.uuid4().hex[:12]
            st["calls"].append(now)
            st["tokens_used"] += est
            st["tickets"][ticket] = est
            st.setdefault("cost_tickets", {})[ticket] = ecost
            st["spent_today"] = round(spent + ecost, 8)
            st["allowed"] += 1
            return {"allowed": True, "reason": "ok", "ticket": ticket}
        return self._locked(go)

    def record(self, actual_tokens, ticket=None, cost=None):
        act = max(0, int(actual_tokens))

        def go(st):
            now, lim = self._clock(), self._limits()
            self._roll(st, now, lim)
            est = st["tickets"].pop(ticket, 0) if ticket else 0
            st["tokens_used"] = max(0, st["tokens_used"] + act - est)
            ecost = st.setdefault("cost_tickets", {}).pop(ticket, 0.0) if ticket else 0.0
            if cost is not None:
                st["spent_today"] = round(max(0.0, st.get("spent_today", 0.0) + float(cost) - ecost), 8)
            if st["spent_today"] > lim["dollars_per_day"] and not st["breaker"]["open"]:
                self._trip(st, now, f"dollars per day limit ${lim['dollars_per_day']:.2f} exceeded "
                                    f"(${st['spent_today']:.4f})")
            if st["tokens_used"] > lim["tokens_per_hour"] and not st["breaker"]["open"]:
                self._trip(st, now, f"tokens per hour limit {lim['tokens_per_hour']} exceeded by actual use "
                                    f"({st['tokens_used']})")
            return {"tokens_used": st["tokens_used"], "spent_today": st["spent_today"], "breaker_open": st["breaker"]["open"]}
        return self._locked(go)

    def reset_breaker(self):
        def go(st):
            st["breaker"].update(open=False, reason=None, closed_at=self._clock(), closed_by="manual")
            return True
        return self._locked(go)

    def status(self):
        def go(st):
            now, lim = self._clock(), self._limits()
            self._roll(st, now, lim)
            b = st["breaker"]
            reopen = None
            if b["open"]:
                reopen = max(b["opened_at"] or 0, b["last_attempt"] or 0) + lim["breaker_reset_minutes"] * 60.0
            return {"used_by": "thinking-box THOUGHT calls (model_client.py) when model_enabled is on",
                    "limits": lim,
                    "calls_last_60s": len(st["calls"]),
                    "tokens_used_this_hour": st["tokens_used"],
                    "tokens_left_this_hour": max(0, lim["tokens_per_hour"] - st["tokens_used"]),
                    "hour_resets_at": _fmt((st["hour_start"] or _hour_start(now)) + 3600),
                    "dollars_spent_today": round(st.get("spent_today", 0.0), 6),
                    "dollars_left_today": round(max(0.0, lim["dollars_per_day"] - st.get("spent_today", 0.0)), 6),
                    "day_resets_at": _fmt((st.get("day_start") or _day_start(now)) + 86400),
                    "breaker": {"state": "OPEN" if b["open"] else "CLOSED", "reason": b["reason"],
                                "opened_at": _fmt(b["opened_at"]) if b["open"] else None,
                                "auto_reset_at": _fmt(reopen), "trips": b.get("trips", 0)},
                    "allowed_total": st["allowed"], "denied_total": st["denied"]}
        return self._locked(go)
