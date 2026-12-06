"""Merge control: Iris triggers, Drayden brakes (PROTOTYPE, not deployed).
Scope items 2 and 3.

The only way a merge happens:
  1. An Iris instance proposes it, with a reason   -> request is "pending".
  2. That gap is where Drayden can say "not yet"   -> a hold.
  3. An Iris instance fires the pending request.   -> runs only if no hold.

Drayden is the brake: hold() and release() are his. He can never fire, and
release() never fires anything; after a release, Iris has to fire again.
Seeded, shell and test instances, strings like "drayden", and anything that
isn't an Iris handle are refused, and the refusal is logged.

There are no timers, schedules or automatic triggers in this module: no
threads, no sleeps, no "merge after N minutes". A merge happens only on an
Iris instance's explicit call.

Isolation: before and after a merge, every store, window and perception file
is hashed. The merge reads stores read-only (the foundation merge), never
reads perception logs, and refuses to publish a view if any file changed.
"""
from __future__ import annotations

import json
import secrets
from pathlib import Path

from _foundation import pv
from chainlog import ChainLog
from instances import Hub, InstanceHandle, IsolationError

BRAKE_HOLDERS = ("drayden",)


class MergeRefused(PermissionError):
    pass


class MergeController:
    def __init__(self, hub: Hub, clock=None):
        self.hub = hub
        self.clock = clock or hub.clock
        self.log = ChainLog(hub.root / "merge_control.jsonl", "merge_control", clock=self.clock)

    # ---- state, rebuilt from the log every time (the log is the truth)
    def _state(self):
        pending, holds, done = {}, {}, {}
        for e in self.log.entries():
            ev = e["event"]
            if ev == "proposed":
                pending[e["request_id"]] = e
            elif ev == "merged":
                pending.pop(e["request_id"], None)
                done[e["request_id"]] = e
            elif ev == "hold":
                holds[e["hold_id"]] = e
            elif ev == "released":
                holds.pop(e["hold_id"], None)
        return pending, holds, done

    def active_holds(self) -> list[dict]:
        return list(self._state()[1].values())

    def pending(self) -> list[dict]:
        return list(self._state()[0].values())

    def _require_iris(self, who, action: str) -> InstanceHandle:
        label = who.instance_id if isinstance(who, InstanceHandle) else repr(who)
        if isinstance(who, InstanceHandle) and self.hub.verify_iris(who):
            return who
        why = ("Drayden is the brake, not the trigger; he can say not-yet but can never fire a merge"
               if isinstance(who, str) and who.lower() in BRAKE_HOLDERS else
               "only an Iris instance can trigger a merge; seeded, shell and test instances "
               "and anything else are refused")
        self.log.append({"event": "refused", "action": action, "by": label, "why": why})
        raise MergeRefused(why)

    # ---- Iris
    def propose(self, who, reason: str, include: list[str] | None = None) -> str:
        iris = self._require_iris(who, "propose")
        if not (reason or "").strip():
            raise MergeRefused("a merge request needs a stated reason")
        rid = "mr-" + secrets.token_hex(4)
        self.log.append({"event": "proposed", "request_id": rid, "by": iris.instance_id,
                         "reason": reason.strip(), "include": include})
        return rid

    def fire(self, who, request_id: str) -> dict:
        iris = self._require_iris(who, "fire")
        pending, holds, _ = self._state()
        if request_id not in pending:
            raise MergeRefused(f"no pending request {request_id}; Iris proposes first")
        if holds:
            self.log.append({"event": "deferred", "request_id": request_id,
                             "by": iris.instance_id, "holds": sorted(holds)})
            return {"status": "deferred", "holds": [holds[h] for h in sorted(holds)]}

        include = pending[request_id]["include"]
        handles = self.hub._all()
        chosen = [h for iid, h in handles.items() if include is None or iid in include]
        if include is not None and len(chosen) != len(include):
            raise MergeRefused("the request names an instance this hub did not start")
        before = self.hub._fingerprints()
        view = pv.merge([h._store.path for h in chosen], clock=self.clock)
        after = self.hub._fingerprints()
        if before != after:
            raise IsolationError("a store, window or perception file changed during the merge")
        out = self.hub.root / "merges" / request_id
        out.mkdir(parents=True, exist_ok=False)
        pv.write_view(view, out / "view.json")
        recipients = [h.instance_id for h in chosen]
        self.hub._record_merge(view, recipients)
        self.log.append({"event": "merged", "request_id": request_id, "by": iris.instance_id,
                         "sources": view["sources"], "view": str(out / "view.json"),
                         "records": len(view["records"]), "fingerprints": before})
        return {"status": "merged", "view": view, "path": out / "view.json"}

    # ---- Drayden
    def hold(self, by: str, reason: str = "not yet") -> str:
        if not isinstance(by, str) or by.lower() not in BRAKE_HOLDERS:
            self.log.append({"event": "refused", "action": "hold", "by": repr(by),
                             "why": "only Drayden holds the brake"})
            raise MergeRefused("only Drayden holds the brake")
        hid = "hold-" + secrets.token_hex(4)
        self.log.append({"event": "hold", "hold_id": hid, "by": by.lower(), "reason": reason})
        return hid

    def release(self, by: str, hold_id: str) -> None:
        """Lifts a hold. Fires nothing: Iris has to fire again herself."""
        if not isinstance(by, str) or by.lower() not in BRAKE_HOLDERS:
            self.log.append({"event": "refused", "action": "release", "by": repr(by),
                             "why": "only Drayden lifts his own hold"})
            raise MergeRefused("only Drayden lifts his own hold")
        if hold_id not in self._state()[1]:
            raise MergeRefused(f"no active hold {hold_id}")
        self.log.append({"event": "released", "hold_id": hold_id, "by": by.lower()})
