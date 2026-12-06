"""First-contact hardware analysis with permission prompts as the ceiling
(PROTOTYPE, not deployed). Scope items 6 and 7.

What it does: the first time Iris meets a device, it works out the most that
device can give her (which inputs, which richness rung) and records one device
profile. It aims for maximum capability, but the device's own permission
prompt is the ethical ceiling: a capability that needs a permission is asked
for once through the platform's normal prompt, a "no" stands, and nothing
tries to reach the same capability another way.

What it does not do: it never calls a real OS permission API and never touches
real hardware. The permission layer is injected (SimulatedPermissions here).
The only real read is box_platform_info(): harmless, read-only platform facts
(OS name, release, machine type, Python version, CPU count). No hostname,
serial, UUID or UDID is ever read or stored.

Device tags carry where Iris was (location and context), never who she was
with (item 7). validate_device_tag() refuses person-shaped fields.
"""
from __future__ import annotations

import os
import platform
import re
import secrets
from typing import Protocol

from _foundation import pv
from chainlog import ChainLog

# Each capability, the permission it needs (None = no prompt), what it adds.
CAPABILITIES = {
    "typed_text":        {"permission": None,                 "adds": "text"},
    "microphone":        {"permission": "microphone",         "adds": "audio in"},
    "speech_to_text":    {"permission": "speech_recognition", "needs": ["microphone"],
                          "adds": "text from speech"},
    "turn_timing":       {"permission": None, "needs": ["microphone"], "adds": "timing"},
    "waveform_features": {"permission": None, "needs": ["microphone", "local_compute"],
                          "adds": "waveform"},
    "local_compute":     {"permission": None,                 "adds": "on-device processing"},
    "speaker_output":    {"permission": None,                 "adds": "audio out"},
    "camera":            {"permission": "camera",             "adds": "video in"},
    "local_storage":     {"permission": "storage",            "adds": "local files"},
    "notifications":     {"permission": "notifications",      "adds": "alerts"},
}

# Facts the injected hardware description may contain. Anything else is refused.
HW_FACT_KEYS = {"has_microphone", "has_camera", "has_speaker", "has_storage",
                "has_notifications", "has_speech_recognition", "cpu_count",
                "os", "os_release", "machine", "python"}

FORBIDDEN_TAG_KEYS = {"person", "owner", "user", "username", "speaker", "speaker_name",
                      "name", "account", "email", "phone_number", "contact",
                      "with", "who", "companion", "voiceprint", "serial", "uuid",
                      "udid", "hostname", "imei", "apple_id"}

PERMISSION_STATES = ("granted", "denied", "not_asked", "restricted", "unavailable")


class DeviceTagError(ValueError):
    pass


class PermissionLayer(Protocol):
    def status(self, permission: str) -> str: ...
    def request(self, permission: str) -> str: ...  # shows the platform prompt once


class SimulatedPermissions:
    """Stands in for an OS permission system. `answers` is what the person taps
    when the prompt shows. Every call is logged so tests can prove the probe
    asked once, never re-asked a "no", and never asked a restricted one."""

    def __init__(self, initial: dict[str, str], answers: dict[str, str] | None = None):
        self.state = dict(initial)
        self.answers = dict(answers or {})
        self.calls: list[tuple[str, str]] = []

    def status(self, permission):
        self.calls.append(("status", permission))
        return self.state.get(permission, "unavailable")

    def request(self, permission):
        self.calls.append(("request", permission))
        if self.state.get(permission) != "not_asked":
            raise AssertionError(f"probe tried to prompt for {permission} in state "
                                 f"{self.state.get(permission)}")
        self.state[permission] = self.answers.get(permission, "denied")
        return self.state[permission]


def box_platform_info() -> dict:
    """Read-only, harmless platform facts. No hostname, serial or ids."""
    return {"os": platform.system(), "os_release": platform.release(),
            "machine": platform.machine(), "python": platform.python_version(),
            "cpu_count": os.cpu_count() or 1}


def new_device_key() -> str:
    """A random local label for a device, minted on first contact and kept on
    that device. It is not derived from any hardware id, so it can't be traced
    back to a serial, and it says nothing about who owns the device."""
    return "dev-" + secrets.token_hex(6)


def _walk_keys(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, f"{path}.{k}"
            yield from _walk_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_keys(v, f"{path}[{i}]")


_POSSESSIVE = re.compile(r"\b[A-Za-z]+['\u2019]s\b")


def validate_device_tag(tag: dict, refuse_names: tuple[str, ...] = ()) -> None:
    """Item 7: a device tag says where Iris was, never who she was with."""
    for k, p in _walk_keys(tag):
        if k.lower() in FORBIDDEN_TAG_KEYS:
            raise DeviceTagError(f"device tag field {p!r} would describe a person or a "
                                 "hardware id; device tags carry place and context only")
    ctx = tag.get("context", "")
    if _POSSESSIVE.search(ctx):
        raise DeviceTagError(f"context {ctx!r} ties the device to a person "
                             "(possessive); describe the place, e.g. 'home office PC'")
    for n in refuse_names:
        if n and re.search(rf"\b{re.escape(n)}\b", ctx, re.I):
            raise DeviceTagError(f"context names a person ({n!r}); place and context only")


def probe(device_class: str, context: str, hw: dict, perms: PermissionLayer) -> dict:
    """Work out the most this device can give, within what permissions allow.

    For each capability the hardware has: if it needs a permission, read the
    status; 'granted' is used; 'not_asked' is asked exactly once through the
    platform prompt and the answer stands; 'denied', 'restricted' and
    'unavailable' are recorded and never asked again or routed around. A
    capability that depends on a blocked one is blocked too; there is no
    fallback route to the same signal.
    """
    if device_class not in pv.DEVICES:
        raise DeviceTagError(f"unknown device class {device_class!r}")
    bad = set(hw) - HW_FACT_KEYS
    if bad:
        raise DeviceTagError(f"hardware facts may not include {sorted(bad)}")
    present = {
        "typed_text": True, "local_compute": (hw.get("cpu_count") or 0) >= 1,
        "microphone": hw.get("has_microphone", False),
        "speech_to_text": hw.get("has_speech_recognition", hw.get("has_microphone", False)),
        "turn_timing": True, "waveform_features": True,
        "speaker_output": hw.get("has_speaker", False),
        "camera": hw.get("has_camera", False),
        "local_storage": hw.get("has_storage", True),
        "notifications": hw.get("has_notifications", False),
    }
    perm_result: dict[str, str] = {}
    caps: dict[str, dict] = {}
    asked: set[str] = set()

    def permission(p):
        if p in perm_result:
            return perm_result[p]
        st = perms.status(p)
        if st not in PERMISSION_STATES:
            st = "unavailable"
        if st == "not_asked" and p not in asked:
            asked.add(p)
            st = perms.request(p)       # the one prompt; its answer is the ceiling
        perm_result[p] = st
        return st

    order = ["typed_text", "local_compute", "microphone", "speech_to_text",
             "turn_timing", "waveform_features", "speaker_output", "camera",
             "local_storage", "notifications"]
    for name in order:
        spec = CAPABILITIES[name]
        if not present[name]:
            caps[name] = {"state": "absent"}
            continue
        blocked_by = [d for d in spec.get("needs", []) if caps[d]["state"] != "available"]
        if blocked_by:
            caps[name] = {"state": "unavailable", "because": f"needs {', '.join(blocked_by)}"}
            continue
        p = spec["permission"]
        if p is None:
            caps[name] = {"state": "available"}
            continue
        st = permission(p)
        caps[name] = ({"state": "available", "permission": p} if st == "granted" else
                      {"state": "blocked_by_permission", "permission": p, "answer": st})

    ok = lambda c: caps[c]["state"] == "available"
    if ok("microphone") and ok("waveform_features"):
        ceiling = "text+waveform"
    elif ok("microphone") and ok("turn_timing"):
        ceiling = "text+timing"
    else:
        ceiling = "text"
    return {"device_class": device_class, "context": context, "hardware": dict(hw),
            "capabilities": caps, "permissions": perm_result,
            "prompts_shown": sorted(asked), "richness_ceiling": ceiling}


class DeviceRegistry:
    """One profile per new device, recorded on first contact, append-only."""

    def __init__(self, path, clock=pv.now_local, refuse_names: tuple[str, ...] = ()):
        self.log = ChainLog(path, "device_profile", clock=clock)
        self.refuse_names = refuse_names

    def profiles(self) -> dict[str, dict]:
        out = {}
        for e in self.log.entries():
            out[e["device_key"]] = e
        return out

    def first_contact(self, device_key: str, device_class: str, context: str,
                      hw: dict, perms: PermissionLayer) -> tuple[dict, bool]:
        """Returns (profile, is_new). A known device is not probed again and
        no prompt is shown again."""
        known = self.profiles().get(device_key)
        if known:
            return known, False
        tag = {"device_key": device_key, "device_class": device_class, "context": context}
        validate_device_tag(tag, self.refuse_names)
        prof = probe(device_class, context, hw, perms)
        validate_device_tag(prof, self.refuse_names)
        return self.log.append({"device_key": device_key, **prof}), True
