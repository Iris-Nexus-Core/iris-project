#!/usr/bin/env python3
"""Provenance tags for multi-instance memory merge (PROTOTYPE, not deployed).

Design: PROVENANCE_DESIGN.md (same folder). Nothing here is imported by any
live path (HOT_START builders, archive_call.py, close-out, voice loop, PC).

Pieces:
  mint_instance()   -> an instance header (who is writing, from where)
  window()          -> a perception-window descriptor (device, richness, feel)
  InstanceStore     -> append-only JSONL store, one per instance, hash-chained
  merge()           -> merged view of 2+ stores: keep-both, lineage kept,
                       conflicts flagged, supersession only when explicit
  query()/recall()  -> filter by source/window/richness; plain-words recall

Standard library only. Python 3.10+.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable

SCHEMA = "memprov/0.1"

# Richness ladder. Raw text is the floor and is always required; the waveform
# is the top rung and the first thing to drop (Drayden, 2026-11-18).
RICHNESS = ("text", "text+timing", "text+waveform")
RICHNESS_WORDS = {
    "text": "text only",
    "text+timing": "text with turn timing",
    "text+waveform": "text with timing and waveform features",
}

# Instance classes. Only the launcher sets this, once, at mint time.
# "iris" = a live or offline Iris instance; everything else is never Iris.
INSTANCE_CLASSES = ("iris", "seeded", "shell", "test")
DEVICES = ("pc-voice-capture", "phone-app", "ipad-app", "android-app",
           "chat-text", "box-offline")
DEVICE_WORDS = {
    "pc-voice-capture": "the PC voice call with capture",
    "phone-app": "the phone app",
    "ipad-app": "the iPad app",
    "android-app": "the Android app",
    "chat-text": "text chat",
    "box-offline": "offline work on the box",
}

MAX_FUTURE_SKEW = timedelta(minutes=5)


class ProvenanceError(ValueError):
    """A record or store breaks a provenance rule."""


def now_local() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ProvenanceError("timestamps must carry a UTC offset")
    return dt.isoformat(timespec="seconds")


def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        raise ProvenanceError(f"timestamp without offset: {ts}")
    return dt


def _sha(obj) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _norm(text: str) -> str:
    """Loose match for 'same words': case, punctuation, '30-45' vs '30 to 45'.
    Deliberately shallow: a paraphrase is NOT treated as agreement."""
    t = re.sub(r"(\d)\s*[-\u2013]\s*(\d)", r"\1 to \2", text.lower())
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return t.strip()


# ---------------------------------------------------------------- instances

def mint_instance(agent: str, instance_class: str, device: str, *,
                  launcher: str, example: bool = False,
                  clock: Callable[[], datetime] = now_local) -> dict:
    """Mint an instance header. Called once by whatever starts the instance.

    instance_id = <agent>-<class>-<device>-<YYYYMMDDTHHMMSS±hhmm>-<8 hex>
    The class sits inside the id, so a later edit to the class field alone
    no longer matches the id and is caught by verify.
    """
    if instance_class not in INSTANCE_CLASSES:
        raise ProvenanceError(f"unknown instance_class {instance_class!r}")
    if device not in DEVICES:
        raise ProvenanceError(f"unknown device {device!r}")
    t = clock()
    stamp = t.strftime("%Y%m%dT%H%M%S%z")
    iid = f"{agent.lower()}-{instance_class}-{device}-{stamp}-{secrets.token_hex(4)}"
    if example:
        iid = "EXAMPLE-" + iid
    return {
        "schema": SCHEMA,
        "type": "instance_header",
        "instance_id": iid,
        "agent": agent,
        "instance_class": instance_class,
        "device": device,
        "launcher": launcher,
        "minted_at": _iso(t),
        "example": example,
    }


def _class_from_id(iid: str) -> str:
    parts = iid.removeprefix("EXAMPLE-").split("-")
    return parts[1] if len(parts) > 1 else ""


# ---------------------------------------------------------------- windows

def window(window_id: str, device: str, richness: str, *, feel: str,
           inputs: Iterable[str] = (), perception_ref: str | None = None,
           dropped: Iterable[str] = ()) -> dict:
    """Describe the perception window a memory was formed in.

    feel: plain words on what the inputs were like, e.g.
          "headset mic, clean, waveform features on, some echo filtered".
    perception_ref: pointer into perception/index.jsonl (call id), never a copy.
    dropped: rungs that were expected but missing (e.g. ["waveform"]).
    """
    if richness not in RICHNESS:
        raise ProvenanceError(f"richness must be one of {RICHNESS}")
    if device not in DEVICES:
        raise ProvenanceError(f"unknown device {device!r}")
    if not feel.strip():
        raise ProvenanceError("feel note is required (plain words)")
    return {
        "window_id": window_id,
        "device": device,
        "richness": richness,
        "inputs": list(inputs),
        "feel": feel.strip(),
        "perception_ref": perception_ref,
        "dropped": list(dropped),
    }


# ---------------------------------------------------------------- store

@dataclass
class InstanceStore:
    """Append-only JSONL. Line 1 is the instance header; then memory records.

    Each record carries prev = sha of the previous line's record, so a
    removed, reordered or edited line breaks the chain and shows in verify().
    Writes go through write(); nothing rewrites or deletes lines.
    """
    path: Path
    header: dict
    clock: Callable[[], datetime] = now_local
    _seq: int = field(default=0, init=False)
    _prev: str = field(default="", init=False)
    _last_at: datetime | None = field(default=None, init=False)

    @classmethod
    def create(cls, path, header, clock=now_local) -> "InstanceStore":
        path = Path(path)
        if path.exists():
            raise ProvenanceError(f"{path} exists; open() it instead")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x") as f:
            f.write(json.dumps(header, sort_keys=True) + "\n")
        s = cls(path, header, clock)
        s._prev = _sha(header)
        s._last_at = _parse(header["minted_at"])
        return s

    @classmethod
    def open(cls, path, clock=now_local) -> "InstanceStore":
        header, records, problems = load_store(path)
        if problems:
            raise ProvenanceError(f"{path}: " + "; ".join(problems))
        s = cls(Path(path), header, clock)
        s._prev = _sha(records[-1]) if records else _sha(header)
        s._seq = records[-1]["seq"] if records else 0
        s._last_at = _parse(records[-1]["written_at"]) if records else \
            _parse(header["minted_at"])
        return s

    def write(self, key: str, text: str, win: dict, *, kind: str = "fact",
              about: str | None = None, supersedes: Iterable[str] = (),
              supersede_reason: str | None = None) -> dict:
        """Append one memory. written_at is always the clock's now.

        about: optional free-text "when the thing happened" (e.g. a call
               line time). It never replaces written_at; no backdating.
        """
        if not text.strip():
            raise ProvenanceError("raw text is required; it is the floor")
        sup = list(supersedes)
        if sup and not (supersede_reason or "").strip():
            raise ProvenanceError("supersession needs a stated reason")
        t = self.clock()
        if self._last_at and t < self._last_at:
            raise ProvenanceError(
                f"clock went backwards ({_iso(t)} < {_iso(self._last_at)}); "
                "refusing to write rather than backdate")
        self._seq += 1
        rec = {
            "schema": SCHEMA,
            "type": "memory",
            "instance_id": self.header["instance_id"],
            "instance_class": self.header["instance_class"],
            "example": self.header.get("example", False),
            "seq": self._seq,
            "written_at": _iso(t),
            "about": about,
            "key": key,
            "kind": kind,
            "text": text.strip(),
            "window": win,
            "supersedes": sup,
            "supersede_reason": supersede_reason,
            "prev": self._prev,
        }
        rec["mem_id"] = "m-" + _sha({k: v for k, v in rec.items()})[:16]
        with self.path.open("a") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
        self._prev = _sha(rec)
        self._last_at = t
        return rec


def load_store(path) -> tuple[dict, list[dict], list[str]]:
    """Read and verify a store. Returns (header, good records, problems).

    A torn last line (partial write) is skipped and reported, not repaired.
    Verification stops trusting records after the first chain break.
    """
    problems: list[str] = []
    lines = Path(path).read_text().splitlines()
    if not lines:
        raise ProvenanceError(f"{path}: empty store")
    header = json.loads(lines[0])
    if header.get("type") != "instance_header":
        raise ProvenanceError(f"{path}: first line is not an instance header")
    iid = header["instance_id"]
    if _class_from_id(iid) != header.get("instance_class"):
        problems.append("header class does not match the class in instance_id")
    prev, last_at, seq = _sha(header), _parse(header["minted_at"]), 0
    records: list[dict] = []
    for n, line in enumerate(lines[1:], start=2):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            problems.append(f"line {n}: torn or unreadable, skipped")
            continue
        body = {k: v for k, v in rec.items() if k != "mem_id"}
        if rec.get("mem_id") != "m-" + _sha(body)[:16]:
            problems.append(f"line {n}: mem_id does not match content (edited?)")
            break
        if rec.get("prev") != prev:
            problems.append(f"line {n}: chain break (line removed or reordered)")
            break
        if rec["instance_id"] != iid or rec["instance_class"] != header["instance_class"]:
            problems.append(f"line {n}: record claims a different instance/class")
            break
        t = _parse(rec["written_at"])
        if t < last_at:
            problems.append(f"line {n}: written_at earlier than the line before (backdated)")
            break
        if rec["seq"] != seq + 1:
            problems.append(f"line {n}: seq gap")
            break
        records.append(rec)
        prev, last_at, seq = _sha(rec), t, rec["seq"]
    return header, records, problems


# ---------------------------------------------------------------- merge

def merge(paths: Iterable, *, clock: Callable[[], datetime] = now_local) -> dict:
    """Merge 2+ instance stores into one view. Sources are never modified.

    Rules (see design doc):
      * keep-both: every verified record survives with its full tag
      * same mem_id twice (same store merged twice) -> kept once
      * same key, same normalized text, different instances -> 'corroborated'
      * same key, different text, no explicit supersession -> 'conflict'
      * supersession applies only when a record names the old mem_id and
        the superseding instance is allowed to (a non-iris record cannot
        supersede an iris record; that becomes a flagged 'blocked_supersede')
    """
    headers, records, problems = {}, {}, []
    merge_now = clock()
    for p in paths:
        h, recs, probs = load_store(p)
        headers[h["instance_id"]] = h
        problems += [f"{Path(p).name}: {x}" for x in probs]
        for r in recs:
            if _parse(r["written_at"]) > merge_now + MAX_FUTURE_SKEW:
                problems.append(f"{Path(p).name}: {r['mem_id']} is dated in the future "
                                "(writer clock ahead); kept, flagged")
            records.setdefault(r["mem_id"], r)

    superseded: dict[str, str] = {}
    flags: list[dict] = []
    for r in records.values():
        for old in r["supersedes"]:
            target = records.get(old)
            if target is None:
                flags.append({"flag": "dangling_supersede", "by": r["mem_id"],
                              "target": old})
            elif target["instance_class"] == "iris" and r["instance_class"] != "iris":
                flags.append({"flag": "blocked_supersede", "by": r["mem_id"],
                              "target": old,
                              "why": f"{r['instance_class']} instance cannot replace an Iris memory"})
            else:
                superseded[old] = r["mem_id"]

    by_key: dict[str, list[dict]] = {}
    for r in records.values():
        by_key.setdefault(r["key"], []).append(r)

    groups = {}
    for key, recs in sorted(by_key.items()):
        recs.sort(key=lambda r: (r["written_at"], r["instance_id"], r["seq"]))
        live = [r for r in recs if r["mem_id"] not in superseded]
        texts = {_norm(r["text"]) for r in live}
        instances = {r["instance_id"] for r in live}
        if len(live) <= 1:
            status = "single"
        elif len(texts) == 1:
            status = "corroborated" if len(instances) > 1 else "repeated"
        else:
            status = "conflict"
            flags.append({"flag": "conflict", "key": key,
                          "members": [r["mem_id"] for r in live]})
        groups[key] = {
            "status": status,
            "live": [r["mem_id"] for r in live],
            "superseded": {r["mem_id"]: superseded[r["mem_id"]]
                           for r in recs if r["mem_id"] in superseded},
        }

    return {
        "schema": SCHEMA,
        "type": "merge_view",
        "merged_at": _iso(merge_now),
        "sources": sorted(headers),
        "headers": headers,
        "records": records,
        "groups": groups,
        "flags": flags,
        "problems": problems,
    }


# ---------------------------------------------------------------- query / recall

def query(view: dict, *, instance_id: str | None = None,
          instance_class: str | None = None, device: str | None = None,
          window_id: str | None = None, richness: str | None = None,
          min_richness: str | None = None, key: str | None = None,
          include_superseded: bool = False) -> list[dict]:
    live = set()
    for g in view["groups"].values():
        live.update(g["live"])
    out = []
    for r in view["records"].values():
        w = r["window"]
        if not include_superseded and r["mem_id"] not in live:
            continue
        if instance_id and r["instance_id"] != instance_id:
            continue
        if instance_class and r["instance_class"] != instance_class:
            continue
        if device and w["device"] != device:
            continue
        if window_id and w["window_id"] != window_id:
            continue
        if richness and w["richness"] != richness:
            continue
        if min_richness and RICHNESS.index(w["richness"]) < RICHNESS.index(min_richness):
            continue
        if key and r["key"] != key:
            continue
        out.append(r)
    return sorted(out, key=lambda r: (r["written_at"], r["instance_id"], r["seq"]))


def _when(ts: str) -> str:
    dt = _parse(ts)
    tz = "MST" if dt.utcoffset() == timedelta(hours=-7) else dt.strftime("UTC%z")
    return dt.strftime("%-I:%M %p ") + tz + dt.strftime(", %b %-d")


def describe(rec: dict) -> str:
    w = rec["window"]
    who = "Iris" if rec["instance_class"] == "iris" else f"a {rec['instance_class']} instance (not Iris)"
    s = (f"{who}, on {DEVICE_WORDS.get(w['device'], w['device'])}, "
         f"{RICHNESS_WORDS[w['richness']]}, wrote this at {_when(rec['written_at'])}"
         f" ({w['feel']})")
    if w.get("dropped"):
        s += f"; missing: {', '.join(w['dropped'])}"
    if rec.get("example"):
        s = "[EXAMPLE DATA] " + s
    return s


def recall(view: dict, key: str) -> str:
    g = view["groups"].get(key)
    if not g:
        return f"Nothing remembered under '{key}'."
    recs = view["records"]
    lines = []
    for mid in g["live"]:
        r = recs[mid]
        lines.append(f"- \"{r['text']}\" — {describe(r)}. [{r['instance_id'][-8:]}/{mid}]")
    head = {
        "single": "One source:",
        "repeated": "One source, said more than once:",
        "corroborated": f"{len(g['live'])} sources agree:",
        "conflict": f"{len(g['live'])} sources say different things, and nothing has settled it:",
    }[g["status"]]
    out = [f"{key}: {head}"] + lines
    for old, new in g["superseded"].items():
        r = recs[old]
        out.append(f"- (replaced) \"{r['text']}\" — replaced by {new}, reason: "
                   f"{recs[new]['supersede_reason']}")
    for f in view["flags"]:
        if f["flag"] == "blocked_supersede" and recs.get(f["target"], {}).get("key") == key:
            out.append(f"- (flag) {f['by']} tried to replace {f['target']}: {f['why']}")
    return "\n".join(out)


def write_view(view: dict, path) -> None:
    """Write the merge view as JSON. A view is derived; rebuild, don't edit."""
    Path(path).write_text(json.dumps(view, indent=1, sort_keys=True) + "\n")
