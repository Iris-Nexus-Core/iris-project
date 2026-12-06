"""Live instances, launch policy and isolation (PROTOTYPE, not deployed).
Scope items 1, 3, 5 and 7.

Hub: starts instances and keeps the registry. Only the Hub mints instances,
through the foundation's mint_instance(), and only within the launcher policy:
an Iris launcher may start Iris (or test) instances, a seeding script may only
start seeded instances, a shell harness may only start shell instances.

InstanceHandle: what one running instance holds. It can write memories to its
own store, append to its own perception log and read only its own things.
Every read or write names no path: the handle can only reach its own folder,
so nothing crosses between instances until Iris merges (merge_control.py).
"""
from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path

from _foundation import pv
from chainlog import ChainLog
from device_probe import validate_device_tag

# Which launcher kinds may mint which classes. Seeded and shell launchers can
# never mint the iris class, so a seeded or shell instance can never be Iris.
LAUNCH_POLICY = {
    "iris-launcher":  {"iris", "test"},
    "seeding-script": {"seeded"},
    "shell-harness":  {"shell"},
    "test-harness":   {"test"},
}


class IsolationError(PermissionError):
    """Something tried to cross from one live instance into another."""


class IdentityError(PermissionError):
    """Something tried to act as Iris without being an Iris instance."""


def file_sha(path) -> str:
    p = Path(path)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


class InstanceHandle:
    """Held by exactly one running instance. Created only by Hub.launch()."""

    __slots__ = ("_hub", "_token", "instance_id", "instance_class", "device",
                 "_dir", "_store", "_window", "_perception")

    def __init__(self, *a, **k):
        raise IdentityError("instances are started by Hub.launch(), not constructed")

    # ---- identity
    @property
    def is_iris(self) -> bool:
        return self._hub.verify_iris(self)

    @property
    def window(self) -> dict:
        return dict(self._window)          # a copy; the original stays untouched

    # ---- writes (own store and own perception only)
    def perceive(self, event: dict) -> dict:
        """Append one perception event (what came in) to this instance's own log."""
        self._hub._check(self)
        if "window_id" in event and event["window_id"] != self._window["window_id"]:
            raise IsolationError("a perception event can only belong to this instance's window")
        return self._perception.append({"window_id": self._window["window_id"], "event": event})

    def remember(self, key: str, text: str, *, kind: str = "fact", about: str | None = None,
                 supersedes=(), supersede_reason: str | None = None,
                 window: dict | None = None) -> dict:
        self._hub._check(self)
        if window is not None and window != self._window:
            raise IsolationError("a memory can only carry this instance's own perception window")
        sup = list(supersedes)
        for old in sup:
            owner_class = self._hub._mem_owner_class(self, old)
            if owner_class == "iris" and self.instance_class != "iris":
                raise IdentityError(f"a {self.instance_class} instance can never overwrite an "
                                    f"Iris memory ({old})")
        return self._store.write(key, text, self._window, kind=kind, about=about,
                                 supersedes=sup, supersede_reason=supersede_reason)

    # ---- reads (own only)
    def own_memories(self) -> list[dict]:
        self._hub._check(self)
        return pv.load_store(self._store.path)[1]

    def own_perception(self) -> list[dict]:
        self._hub._check(self)
        return self._perception.entries()


class Hub:
    def __init__(self, root, clock=pv.now_local, example: bool = True):
        self.root, self.clock, self.example = Path(root), clock, example
        self.root.mkdir(parents=True, exist_ok=True)
        self.registry = ChainLog(self.root / "registry.jsonl", "instance_launch", clock=clock)
        self._tokens: dict[str, str] = {}
        self._handles: dict[str, InstanceHandle] = {}
        self._merged_mem_class: dict[str, str] = {}   # mem_id -> class, from completed merges
        self._merged_into: dict[str, set] = {}        # mem_id -> instances that received the view

    # ---- launch
    def launch(self, *, launcher_kind: str, instance_class: str, device: str,
               context: str, window_id: str, richness: str, feel: str,
               inputs=(), dropped=(), device_profile: dict | None = None,
               agent: str = "iris") -> InstanceHandle:
        allowed = LAUNCH_POLICY.get(launcher_kind)
        if allowed is None:
            raise IdentityError(f"unknown launcher kind {launcher_kind!r}")
        if instance_class not in allowed:
            raise IdentityError(f"a {launcher_kind} may not start a {instance_class!r} instance"
                                + (" (seeded and shell instances are never Iris)"
                                   if instance_class == "iris" else ""))
        validate_device_tag({"device_class": device, "context": context})
        if device_profile is not None:
            ceiling = device_profile["richness_ceiling"]
            if pv.RICHNESS.index(richness) > pv.RICHNESS.index(ceiling):
                raise pv.ProvenanceError(
                    f"richness {richness} is above this device's permitted ceiling {ceiling}")
            if device_profile["device_class"] != device:
                raise pv.ProvenanceError("device profile is for a different device class")
        header = pv.mint_instance(agent, instance_class, device,
                                  launcher=f"{launcher_kind}: {context}",
                                  example=self.example, clock=self.clock)
        iid = header["instance_id"]
        d = self.root / "instances" / iid
        win = pv.window(window_id, device, richness, feel=feel, inputs=inputs,
                        dropped=dropped, perception_ref=f"{iid}/perception.jsonl")
        store = pv.InstanceStore.create(d / "store.jsonl", header, clock=self.clock)
        (d / "window.json").write_text(json.dumps(win, sort_keys=True) + "\n")
        perception = ChainLog(d / "perception.jsonl", "perception", clock=self.clock)

        h = object.__new__(InstanceHandle)
        token = secrets.token_hex(16)
        for k, v in dict(_hub=self, _token=token, instance_id=iid,
                         instance_class=instance_class, device=device, _dir=d,
                         _store=store, _window=win, _perception=perception).items():
            object.__setattr__(h, k, v)
        self._tokens[iid] = token
        self._handles[iid] = h
        self.registry.append({
            "instance_id": iid, "instance_class": instance_class, "device": device,
            "context": context, "launcher_kind": launcher_kind,
            "device_key": (device_profile or {}).get("device_key"),
            "window_sha": file_sha(d / "window.json")})
        return h

    # ---- identity checks
    def _check(self, h) -> None:
        if not isinstance(h, InstanceHandle) or self._tokens.get(
                getattr(h, "instance_id", None)) != getattr(h, "_token", None):
            raise IdentityError("not a handle this hub started")

    def verify_iris(self, h) -> bool:
        """Iris = started by this hub, under an Iris launcher, with class iris
        in the header and in the minted id, and a store that verifies clean."""
        try:
            self._check(h)
        except IdentityError:
            return False
        reg = {e["instance_id"]: e for e in self.registry.entries()}.get(h.instance_id)
        if not reg or reg["instance_class"] != "iris" or reg["launcher_kind"] != "iris-launcher":
            return False
        header, _, probs = pv.load_store(h._store.path)
        return (not probs and header["instance_class"] == "iris"
                and pv._class_from_id(header["instance_id"]) == "iris")

    # ---- isolation
    def read_store(self, requester, target_iid: str) -> list[dict]:
        """The only cross-instance read path, and it refuses: before a merge an
        instance sees only itself. After a merge it sees the merge view."""
        self._check(requester)
        if requester.instance_id != target_iid:
            raise IsolationError("live instances cannot read each other's stores; "
                                 "nothing crosses until Iris merges")
        return requester.own_memories()

    def read_perception(self, requester, target_iid: str) -> list[dict]:
        self._check(requester)
        if requester.instance_id != target_iid:
            raise IsolationError("perception windows never cross between instances, "
                                 "not even after a merge")
        return requester.own_perception()

    def _mem_owner_class(self, requester, mem_id: str) -> str | None:
        own = {r["mem_id"] for r in pv.load_store(requester._store.path)[1]}
        if mem_id in own:
            return requester.instance_class
        if mem_id in self._merged_mem_class:
            if requester.instance_id not in self._merged_into.get(mem_id, set()):
                raise IsolationError(f"{mem_id} was not in a merge view this instance received")
            return self._merged_mem_class[mem_id]
        raise IsolationError(f"{mem_id} is not visible to this instance (no merge has shared it)")

    # ---- used by merge_control only
    def _all(self) -> dict[str, InstanceHandle]:
        return dict(self._handles)

    def _fingerprints(self) -> dict[str, dict]:
        return {iid: {"store": file_sha(h._store.path),
                      "window": file_sha(h._dir / "window.json"),
                      "perception": file_sha(h._dir / "perception.jsonl")}
                for iid, h in self._handles.items()}

    def _record_merge(self, view: dict, recipients) -> None:
        for mid, r in view["records"].items():
            self._merged_mem_class[mid] = r["instance_class"]
            self._merged_into.setdefault(mid, set()).update(recipients)
