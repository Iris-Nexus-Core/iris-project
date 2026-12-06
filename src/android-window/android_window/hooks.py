"""Hook registry: the commands the channel is allowed to carry.

Defined terms
- Hook: a named, reviewed command with strict argument checks, the exact
  shell argv it sends, and a parser that turns raw output into a small,
  plain result. Raw device output never leaves the hook.
- Tier: "read" hooks only look. "mutate" hooks change something on the
  phone; each call needs its own approval (see approval.py) and an Iris
  provenance.
- The registry is the ceiling. A capability that is not a hook cannot be
  used through the window. Hooks that would read what a phone permission
  normally guards (microphone, camera, screen contents, message or
  notification text, location, contacts) are deliberately absent, and
  REFUSED_CAPABILITIES lists them so adding one is a visible decision.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

from .protocol import ProtocolError

PKG_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+")

REFUSED_CAPABILITIES = {
    "screen_capture": "screen contents; guarded like a permission, needs the owner's consent",
    "screen_record": "same as screen_capture",
    "microphone": "audio stays local; no audio through the window",
    "camera": "guarded by the camera permission",
    "notification_text": "message contents; only counts are allowed",
    "sms_read": "message contents",
    "contacts_read": "personal data guarded by a permission",
    "location_read": "guarded by the location permission",
    "input_events": "tapping or typing on the phone; would let the window act as the user",
    "install_package": "installs need Drayden's go and the owner's consent",
}


@dataclass(frozen=True)
class Hook:
    name: str
    tier: str                                   # "read" | "mutate"
    summary: str
    check_args: Callable[[dict], dict]          # returns cleaned args or raises
    commands: Callable[[dict], list[list[str]]] # one or more argv lists
    parse: Callable[[list[str], dict], Any]     # stdout per command -> result
    undo: str = ""                              # how to reverse a mutate hook


class HookRegistry:
    def __init__(self):
        self._hooks: dict[str, Hook] = {}

    def register(self, hook: Hook) -> None:
        if hook.tier not in ("read", "mutate"):
            raise ValueError("tier must be 'read' or 'mutate'")
        if hook.name in self._hooks:
            raise ValueError(f"hook {hook.name!r} already registered")
        if hook.name in REFUSED_CAPABILITIES:
            raise ValueError(f"{hook.name!r} is a refused capability: "
                             f"{REFUSED_CAPABILITIES[hook.name]}")
        if hook.tier == "mutate" and not hook.undo:
            raise ValueError("a mutating hook must say how to undo it")
        self._hooks[hook.name] = hook

    def get(self, name: str) -> Hook:
        if name not in self._hooks:
            raise ProtocolError("unknown_hook", f"no hook named {name!r}")
        return self._hooks[name]

    def names(self, tier: str | None = None) -> list[str]:
        return sorted(n for n, h in self._hooks.items() if tier is None or h.tier == tier)


# ---------------------------------------------------------------- arg checks
def no_args(args: dict) -> dict:
    if args:
        raise ProtocolError("bad_args", f"this hook takes no arguments, got {sorted(args)}")
    return {}


def _only(args: dict, allowed: set[str]) -> None:
    extra = set(args) - allowed
    if extra:
        raise ProtocolError("bad_args", f"unexpected arguments {sorted(extra)}")


# ---------------------------------------------------------------- parsers
def _kv(text: str, sep: str = ":") -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        if sep in line:
            k, v = line.split(sep, 1)
            out[k.strip()] = v.strip()
    return out


def parse_battery(outs, args):
    kv = _kv(outs[0])
    try:
        level, scale = int(kv["level"]), int(kv.get("scale", "100"))
    except (KeyError, ValueError):
        raise ProtocolError("parse_error", "battery level not found")
    status = {"1": "unknown", "2": "charging", "3": "discharging", "4": "not charging",
              "5": "full"}.get(kv.get("status", ""), "unknown")
    plugged = [s for s in ("AC", "USB", "Wireless") if kv.get(f"{s} powered") == "true"]
    temp = kv.get("temperature")
    return {"percent": round(100 * level / scale), "status": status, "plugged": plugged,
            "temperature_c": round(int(temp) / 10, 1) if temp and temp.isdigit() else None}


def parse_memory(outs, args):
    kv = {k: int(v.split()[0]) for k, v in _kv(outs[0]).items() if v.split() and v.split()[0].isdigit()}
    if "MemTotal" not in kv:
        raise ProtocolError("parse_error", "MemTotal not found")
    mb = lambda kb: round(kb / 1024)
    swap_used = kv.get("SwapTotal", 0) - kv.get("SwapFree", 0)
    return {"total_mb": mb(kv["MemTotal"]), "available_mb": mb(kv.get("MemAvailable", 0)),
            "swap_total_mb": mb(kv.get("SwapTotal", 0)), "swap_used_mb": mb(swap_used)}


def parse_storage(outs, args):
    lines = [l for l in outs[0].splitlines() if l.strip()]
    if len(lines) < 2:
        raise ProtocolError("parse_error", "df output too short")
    f = lines[-1].split()
    try:
        size, used, avail = int(f[1]), int(f[2]), int(f[3])
    except (IndexError, ValueError):
        raise ProtocolError("parse_error", "df columns not numeric")
    gb = lambda kb: round(kb / 1024 / 1024, 1)
    return {"total_gb": gb(size), "used_gb": gb(used), "free_gb": gb(avail),
            "percent_used": round(100 * used / size) if size else None}


_TOP_RE = re.compile(r"(?:topResumedActivity|mResumedActivity|ResumedActivity)[=:].*?\s"
                     r"([A-Za-z][\w.]*)/([\w.$]+)")


def parse_foreground(outs, args):
    m = _TOP_RE.search(outs[0])
    return {"package": m.group(1) if m else None}


def parse_notifications(outs, args):
    # Counts only. Titles, ticker text and contents are never returned.
    pkgs = re.findall(r"NotificationRecord\([^)]*pkg=([\w.]+)", outs[0])
    by_pkg: dict[str, int] = {}
    for p in pkgs:
        by_pkg[p] = by_pkg.get(p, 0) + 1
    return {"total": len(pkgs), "by_package": dict(sorted(by_pkg.items()))}


def check_list_packages(args):
    _only(args, {"scope"})
    scope = args.get("scope", "third_party")
    if scope not in ("third_party", "system", "all"):
        raise ProtocolError("bad_args", "scope must be third_party, system or all")
    return {"scope": scope}


def cmd_list_packages(a):
    flag = {"third_party": ["-3"], "system": ["-s"], "all": []}[a["scope"]]
    return [["pm", "list", "packages", *flag]]


def parse_packages(outs, args):
    pk = sorted(l.split(":", 1)[1].strip() for l in outs[0].splitlines()
                if l.startswith("package:"))
    return {"scope": args["scope"], "count": len(pk), "packages": pk}


ANIM_KEYS = ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")
ANIM_VALUES = ("0", "0.5", "1", "1.5", "2")


def check_anim(args):
    _only(args, {"scale"})
    s = str(args.get("scale", ""))
    if s in ("1.0", "0.0", "2.0", "1.50"):
        s = s.rstrip("0").rstrip(".") or "0"
    if s not in ANIM_VALUES:
        raise ProtocolError("bad_args", f"scale must be one of {ANIM_VALUES}")
    return {"scale": s}


def check_pkg(args):
    _only(args, {"package"})
    p = args.get("package", "")
    if not isinstance(p, str) or not PKG_RE.fullmatch(p) or len(p) > 150:
        raise ProtocolError("bad_args", "package must be an Android package name")
    if p in ("android", "com.android.systemui", "com.android.phone",
             "com.samsung.android.lool", "com.android.settings"):
        raise ProtocolError("bad_args", f"{p} is a core system package; refused")
    return {"package": p}


def default_registry() -> HookRegistry:
    r = HookRegistry()
    r.register(Hook("battery", "read", "Battery percent, charging state, temperature.",
                    no_args, lambda a: [["dumpsys", "battery"]], parse_battery))
    r.register(Hook("memory", "read", "Total and available RAM, swap in use.",
                    no_args, lambda a: [["cat", "/proc/meminfo"]], parse_memory))
    r.register(Hook("storage", "read", "Internal storage size, used and free.",
                    no_args, lambda a: [["df", "-k", "/data"]], parse_storage))
    r.register(Hook("foreground_app", "read", "Package name of the app on screen (name only).",
                    no_args, lambda a: [["dumpsys", "activity", "activities"]], parse_foreground))
    r.register(Hook("notifications_count", "read", "How many notifications, per app. No text.",
                    no_args, lambda a: [["dumpsys", "notification"]], parse_notifications))
    r.register(Hook("list_packages", "read", "Installed package names.",
                    check_list_packages, cmd_list_packages, parse_packages))
    r.register(Hook("set_animation_scale", "mutate",
                    "Set the three Developer-options animation scales to one value.",
                    check_anim,
                    lambda a: [["settings", "put", "global", k, a["scale"]] for k in ANIM_KEYS],
                    lambda outs, a: {"set": {k: a["scale"] for k in ANIM_KEYS}},
                    undo="set_animation_scale with scale 1 (the Android default)"))
    r.register(Hook("force_stop_app", "mutate",
                    "Stop one app's processes now (like Settings > Force stop).",
                    check_pkg, lambda a: [["am", "force-stop", a["package"]]],
                    lambda outs, a: {"stopped": a["package"]},
                    undo="nothing to undo; the app starts again when opened"))
    return r
