"""Transports: how the controller reaches adbd on the phone.

A transport runs one command on the device and returns (exit code, stdout,
stderr). It never keeps anything running on the phone.

- MockTransport: a simulated phone for tests. It can be told to drop, refuse
  or come back so the reconnect logic can be exercised without hardware.
- AdbTransport: the real thing, a thin wrapper around the adb client. It is
  written but has NOT been executed against any device. Every adb call goes
  through `_run`, which tests replace, so no test ever starts adb.

Endpoints are tried in order: USB first, then wireless debugging (an
already-paired host connecting with `adb connect` or mDNS discovery). Pairing
itself (`adb pair`) needs a person to read a code off the phone, so the
transport only ever *reports* that pairing is needed; it never pairs on its
own and never accepts the code through the channel.
"""
from __future__ import annotations

import re
import shlex
import subprocess
from dataclasses import dataclass
from typing import Callable, Protocol


class TransportError(RuntimeError):
    """The device could not be reached (as opposed to a command failing)."""


@dataclass(frozen=True)
class Endpoint:
    kind: str           # "usb" or "wifi"
    address: str        # USB: adb serial (held in memory only). Wi-Fi: "ip:port" or "mdns"

    def label(self) -> str:
        # Never print a USB serial; it is a hardware id.
        return "usb" if self.kind == "usb" else f"wifi:{self.address}"


class Transport(Protocol):
    def connect(self, endpoint: Endpoint) -> str: ...      # returns "device", "unauthorized", "offline", "absent", "needs_pairing"
    def shell(self, argv: list[str], timeout_s: float) -> tuple[int, str, str]: ...
    def disconnect(self) -> None: ...


# --------------------------------------------------------------------------
# Mock: a simulated Android phone.
# --------------------------------------------------------------------------
class MockTransport:
    """Simulated phone. `outputs` maps a joined argv to canned stdout.
    `reachable` maps endpoint kind -> state returned by connect().
    Set `alive=False` to simulate a dropped link (unplug, Wi-Fi change)."""

    DEFAULT_OUTPUTS = {
        "echo __pw_ok__": "__pw_ok__\n",
        "dumpsys battery": (
            "Current Battery Service state:\n  AC powered: false\n  USB powered: true\n"
            "  Wireless powered: false\n  status: 2\n  health: 2\n  present: true\n"
            "  level: 81\n  scale: 100\n  voltage: 4180\n  temperature: 312\n"
            "  technology: Li-ion\n"),
        "cat /proc/meminfo": (
            "MemTotal:        3743212 kB\nMemFree:          112340 kB\n"
            "MemAvailable:     980112 kB\nBuffers:            2048 kB\n"
            "Cached:          900120 kB\nSwapTotal:       4194300 kB\n"
            "SwapFree:        3410020 kB\n"),
        "df -k /data": (
            "Filesystem      1K-blocks     Used Available Use% Mounted on\n"
            "/dev/block/dm-48 111498496 80279936  31218560  72% /data\n"),
        "dumpsys activity activities": (
            "ACTIVITY MANAGER ACTIVITIES (dumpsys activity activities)\n"
            "  topResumedActivity=ActivityRecord{1a2b u0 com.facebook.katana/.LoginActivity t12}\n"),
        "dumpsys notification": (
            "Current Notification Manager state:\n  Notification List:\n"
            "    NotificationRecord(0x01: pkg=com.whatsapp user=UserHandle{0} id=1)\n"
            "    NotificationRecord(0x02: pkg=com.whatsapp user=UserHandle{0} id=2)\n"
            "    NotificationRecord(0x03: pkg=com.google.android.gm user=UserHandle{0} id=7)\n"
            "      tickerText=SHOULD_NEVER_BE_RETURNED\n"),
        "pm list packages -3": "package:com.whatsapp\npackage:us.zoom.videomeetings\n"
                               "package:com.facebook.katana\npackage:com.life360.android.safetymapd\n",
        "pm list packages -s": "package:android\npackage:com.android.systemui\n",
        "pm list packages": "package:android\npackage:com.whatsapp\n",
    }

    def __init__(self, reachable: dict[str, str] | None = None,
                 outputs: dict[str, str] | None = None):
        self.reachable = dict(reachable or {"usb": "device"})
        self.outputs = dict(self.DEFAULT_OUTPUTS)
        self.outputs.update(outputs or {})
        self.alive = False
        self.current: Endpoint | None = None
        self.calls: list[list[str]] = []
        self.connects: list[str] = []
        self.hang_on: set[str] = set()     # commands that time out
        self.settings: dict[str, str] = {}

    def connect(self, endpoint: Endpoint) -> str:
        self.connects.append(endpoint.kind)
        state = self.reachable.get(endpoint.kind, "absent")
        if state == "device":
            self.alive, self.current = True, endpoint
        return state

    def shell(self, argv, timeout_s):
        self.calls.append(list(argv))
        if not self.alive:
            raise TransportError("device not reachable")
        cmd = " ".join(argv)
        if cmd in self.hang_on:
            raise TimeoutError(cmd)
        if argv[:3] == ["settings", "put", "global"]:
            self.settings[argv[3]] = argv[4]
            return 0, "", ""
        if argv[:2] == ["am", "force-stop"]:
            return 0, "", ""
        if cmd in self.outputs:
            return 0, self.outputs[cmd], ""
        return 127, "", f"/system/bin/sh: {argv[0]}: not found\n"

    def disconnect(self):
        self.alive, self.current = False, None

    # test helpers
    def drop(self):
        self.alive = False


# --------------------------------------------------------------------------
# Real ADB transport. Written, reviewed, NOT executed against any device.
# --------------------------------------------------------------------------
SAFE_ARG = re.compile(r"[A-Za-z0-9._:/=,@%+-]{1,200}")


class AdbTransport:
    """Wraps the adb client (platform-tools). The adb server on the controller
    host holds the authorization key (~/.android/adbkey). The phone trusts that
    key because a person tapped "Allow" on the phone; this class never copies,
    reads or moves that key.

    adb shell joins its arguments with spaces and hands them to sh on the
    phone, so every argument is checked against SAFE_ARG and quoted. Hooks
    also validate their own arguments before they get here.
    """

    def __init__(self, adb_path: str = "adb",
                 runner: Callable[..., subprocess.CompletedProcess] | None = None):
        self.adb_path = adb_path
        self._runner = runner or subprocess.run
        self.serial: str | None = None   # in memory only; never logged

    def _run(self, args: list[str], timeout_s: float) -> subprocess.CompletedProcess:
        return self._runner([self.adb_path, *args], capture_output=True, text=True,
                            timeout=timeout_s)

    def _state_for(self, serial: str) -> str:
        cp = self._run(["devices"], 10)
        for line in cp.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[0] == serial:
                return parts[1]          # device / unauthorized / offline
        return "absent"

    def connect(self, endpoint: Endpoint) -> str:
        if endpoint.kind == "usb":
            state = self._state_for(endpoint.address)
            if state == "offline":
                self._run(["reconnect", "offline"], 10)
                state = self._state_for(endpoint.address)
            if state == "device":
                self.serial = endpoint.address
            return state
        if endpoint.kind == "wifi":
            target = endpoint.address
            if target == "mdns":
                target = self._discover_mdns()
                if target is None:
                    return "absent"
            cp = self._run(["connect", target], 15)
            out = (cp.stdout + cp.stderr).lower()
            if "connected to" in out:
                state = self._state_for(target)
                if state == "device":
                    self.serial = target
                return state
            if "failed to authenticate" in out or "unauthorized" in out:
                return "needs_pairing"
            return "absent"
        raise ValueError(f"unknown endpoint kind {endpoint.kind!r}")

    def _discover_mdns(self) -> str | None:
        """Find an already-paired phone's current wireless-debugging port.
        The port changes every time wireless debugging is turned on."""
        cp = self._run(["mdns", "services"], 10)
        for line in cp.stdout.splitlines():
            if "_adb-tls-connect._tcp" in line:
                m = re.search(r"(\d+\.\d+\.\d+\.\d+:\d+)", line)
                if m:
                    return m.group(1)
        return None

    def shell(self, argv, timeout_s):
        if self.serial is None:
            raise TransportError("not connected")
        for a in argv:
            if not SAFE_ARG.fullmatch(a):
                raise ValueError(f"unsafe shell argument {a!r}")
        try:
            cp = self._run(["-s", self.serial, "shell", " ".join(shlex.quote(a) for a in argv)],
                           timeout_s)
        except subprocess.TimeoutExpired:
            raise TimeoutError(" ".join(argv)) from None
        err = (cp.stderr or "").lower()
        lost = ("device offline", "no devices/emulators found", "protocol fault",
                "connection reset", "closed")
        if cp.returncode != 0 and (any(m in err for m in lost)
                                   or ("device" in err and "not found" in err)):
            self.serial = None
            raise TransportError(cp.stderr.strip() or "device lost")
        return cp.returncode, cp.stdout, cp.stderr

    def disconnect(self):
        if self.serial and ":" in self.serial:
            self._run(["disconnect", self.serial], 10)
        self.serial = None
