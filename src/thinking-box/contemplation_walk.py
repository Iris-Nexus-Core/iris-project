#!/usr/bin/env python3
"""Post-call contemplation through the thinking box's beat loop.

Directed by Drayden on voice call cab8967e, 2026-11-25 about 1:22 AM MST: the post-call contemplation should get a
pulse instead of being written as one flat text dump. Content and depth stay exactly the same; only the execution
mechanism changes.

How it works (standard library only, no model calls, no network):
  1. The close-out driver (core/closeout.py step 12 'journal') fills the JOURNAL section of the notes exactly as
     before, splits it into units (sentences and line ends; joining the units gives back the same bytes) and writes
     a request into the box's handoff/contemplation/ folder. It does this only when config
     thinking_box.contemplation_via_beat_loop is true AND the running box has announced the capability in
     run/capabilities.json (written at box start by code that has this module).
  2. The box takes the request on an idle full beat and walks it ONE UNIT PER BEAT (contemplation_beats_per_unit,
     default 1) at contemplation_beats_per_minute (default 3600 = 60 Hz) while the walk lasts, then goes back to its
     configured rate. Each beat records the unit beside a small perception snapshot (box mode, top triage items,
     the ambient/audio summary). If Drayden takes a turn the box quiets as always and the walk pauses; it resumes on
     the next full beat.
  3. When the last unit has had its beat, the box joins the units it walked, writes the per-beat trace to
     ai-memory/contemplation/beats/<call8>-<YYYYmmdd-HHMMSS>.beats.jsonl and a result file next to the request.
  4. The driver checks the walked text is byte-identical to what it sent (sha256) and appends THAT text to
     contemplation/journal.md through its normal append-only path (same backups, same guard). If the box is not
     running, lacks the capability, the toggle is off, the run is a shadow, or the walk does not finish in time,
     the driver appends the same text directly and records why. The journal content is identical either way.

The box never writes the journal itself; only the driver does (one writer, append-only checks unchanged).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA_REQ = "thinking-box/contemplation-walk-request/v1"
SCHEMA_RES = "thinking-box/contemplation-walk-result/v1"
CAPABILITY = "contemplation_walk"
MST = timezone(timedelta(hours=-7), "MST")
# a unit ends after sentence punctuation (plus closing quotes/brackets) and its following spaces, or at a line end
_UNIT_RE = re.compile(r'.*?(?:[.!?]+["\')\]\u201d\u2019]*[ \t]+|\n|\Z)', re.S)


def split_units(text: str) -> list:
    """Sentence/line units whose concatenation is exactly `text` (asserted)."""
    units, pos = [], 0
    while pos < len(text):
        m = _UNIT_RE.match(text, pos)
        end = m.end() if m and m.end() > pos else len(text)
        units.append(text[pos:end])
        pos = end
    assert "".join(units) == text
    return units


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now_human(t=None):
    return datetime.fromtimestamp(t or time.time(), MST).strftime("%Y-%m-%d %-I:%M:%S %p MST")


def _atomic_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def inbox_dir(handoff_dir) -> Path:
    return Path(handoff_dir) / "contemplation"


# ------------------------------------------------------------------ driver side
def box_ready(job_dir, cfg_file):
    """(ok, reason). ok only when the toggle is on and the running box process announced the capability."""
    job_dir = Path(job_dir)
    try:
        blk = json.loads(Path(cfg_file).read_text(encoding="utf-8")).get("thinking_box", {})
    except (OSError, ValueError) as e:
        return False, f"toggle off (thinking-box config unreadable: {type(e).__name__})"
    if blk.get("contemplation_via_beat_loop") is not True:
        return False, "toggle contemplation_via_beat_loop is off"
    if blk.get("enabled") is not True:
        return False, "thinking box is disabled in config"
    try:
        cap = json.loads((job_dir / "run" / "capabilities.json").read_text(encoding="utf-8"))
        pid = int((job_dir / "run" / "thinking_box.pid").read_text().strip())
    except (OSError, ValueError):
        return False, "running box has no contemplation-walk capability (box restart needed to load the new code)"
    if CAPABILITY not in (cap.get("features") or []) or int(cap.get("pid", -1)) != pid:
        return False, "running box has no contemplation-walk capability (box restart needed to load the new code)"
    try:
        os.kill(pid, 0)
    except OSError:
        return False, f"thinking box pid {pid} is not running"
    return True, f"box pid {pid} ready"


def request(handoff_dir, call8: str, text: str, source="core/closeout.py step 12") -> dict:
    units = split_units(text)
    rid = f"{call8}-{datetime.now(MST):%Y%m%d-%H%M%S}-{os.getpid()}"
    req = {"schema": SCHEMA_REQ, "id": rid, "call8": call8, "source": source, "created": _now_human(),
           "units": units, "text_sha256": sha(text), "bytes": len(text.encode("utf-8"))}
    _atomic_json(inbox_dir(handoff_dir) / f"{rid}.request.json", req)
    return req


def wait_result(handoff_dir, rid: str, timeout_s: float, poll_s=0.05, sleep=time.sleep, clock=time.monotonic):
    p = inbox_dir(handoff_dir) / f"{rid}.result.json"
    end = clock() + timeout_s
    while True:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if clock() >= end:
            return None
        sleep(poll_s)


# ------------------------------------------------------------------ box side
def perception_brief(tr, mode, bpm, beats_committed, tr_age_s):
    tr = tr or {}
    rel = tr.get("relevant") or []
    amb = tr.get("ambient") or {}
    aud = tr.get("audio")
    brief = {"mode": mode, "bpm": bpm, "beats_committed": beats_committed,
             "perception_age_s": None if tr_age_s is None else round(tr_age_s, 2),
             "top": [[r.get("ref"), r.get("score")] for r in rel[:3]],
             "ambient": amb.get("summary") if isinstance(amb, dict) else None}
    if isinstance(aud, dict):
        brief["audio"] = {k: v for k, v in aud.items() if isinstance(v, (str, int, float, bool)) or v is None}
    return brief


class Walker:
    """One request at a time. poll() looks for requests (cheap, at most every 0.5 s); step() walks one beat."""

    def __init__(self, handoff_dir, trace_dir, log=None, clock=time.monotonic):
        self.inbox = inbox_dir(handoff_dir)
        self.trace_dir = Path(trace_dir)
        self.log = log
        self.clock = clock
        self.cur = None
        self._next_poll = 0.0

    @property
    def active(self):
        return self.cur is not None

    def _info(self, msg, *a):
        if self.log:
            self.log.info(msg, *a)

    def poll(self, force=False):
        if self.cur is not None:
            return True
        now = self.clock()
        if not force and now < self._next_poll:
            return False
        self._next_poll = now + 0.5
        try:
            reqs = sorted(self.inbox.glob("*.request.json"))
        except OSError:
            return False
        for p in reqs:
            walking = p.with_name(p.name.replace(".request.json", ".walking.json"))
            try:
                os.replace(p, walking)
                req = json.loads(walking.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                self._info("contemplation request unreadable %s: %r", p.name, e)
                continue
            units = req.get("units")
            if req.get("schema") != SCHEMA_REQ or not isinstance(units, list) or not all(isinstance(u, str) for u in units) \
                    or sha("".join(units)) != req.get("text_sha256"):
                self._result(req, walking, ok=False, error="bad request (schema, units or sha256)")
                continue
            self.cur = {"req": req, "path": walking, "i": 0, "beat_n": 0, "walked": [], "trace": [],
                        "t0": time.time(), "m0": self.clock()}
            self._info("contemplation walk START %s: %d unit(s), %d B", req.get("id"), len(units), req.get("bytes", 0))
            return True
        return False

    def step(self, perception: dict, beats_per_unit=1):
        """One beat of the walk. Returns True while still walking."""
        c = self.cur
        if c is None:
            return False
        c["beat_n"] += 1
        if (c["beat_n"] - 1) % max(1, int(beats_per_unit)) == 0:
            u = c["req"]["units"][c["i"]]
            c["walked"].append(u)
            c["trace"].append({"beat": c["beat_n"], "unit": c["i"], "t_s": round(self.clock() - c["m0"], 4),
                               "text": u, "perception": perception})
            c["i"] += 1
        if c["i"] >= len(c["req"]["units"]):
            self._finish()
            return False
        return True

    def _finish(self):
        c, self.cur = self.cur, None
        req = c["req"]
        text = "".join(c["walked"])
        dur = self.clock() - c["m0"]
        trace_path = None
        try:
            self.trace_dir.mkdir(parents=True, exist_ok=True)
            trace_path = self.trace_dir / f"{req.get('call8', 'call')}-{datetime.fromtimestamp(c['t0'], MST):%Y%m%d-%H%M%S}.beats.jsonl"
            head = {"type": "head", "id": req.get("id"), "call8": req.get("call8"), "started": _now_human(c["t0"]),
                    "units": len(req["units"]), "beats": c["beat_n"], "seconds": round(dur, 3),
                    "note": "per-beat walk of the post-call contemplation; the journal entry itself is in contemplation/journal.md"}
            with open(trace_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(head, ensure_ascii=False) + "\n")
                for row in c["trace"]:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as e:
            self._info("contemplation trace write failed: %r", e)
            trace_path = None
        hz = (c["beat_n"] - 1) / dur if dur > 0 and c["beat_n"] > 1 else None
        self._result(req, c["path"], ok=sha(text) == req["text_sha256"], text=text, beats=c["beat_n"],
                     units=len(c["walked"]), seconds=round(dur, 3), achieved_hz=round(hz, 1) if hz else None,
                     trace=str(trace_path) if trace_path else None, started=_now_human(c["t0"]))
        self._info("contemplation walk DONE %s: %d unit(s) over %d beat(s) in %.2fs (%s Hz)", req.get("id"),
                   len(c["walked"]), c["beat_n"], dur, round(hz, 1) if hz else "n/a")

    def _result(self, req, path, ok, **kw):
        rid = req.get("id") or Path(path).name.split(".")[0]
        res = {"schema": SCHEMA_RES, "id": rid, "call8": req.get("call8"), "ok": bool(ok), "finished": _now_human(),
               "text_sha256": sha(kw["text"]) if "text" in kw else None, **kw}
        _atomic_json(self.inbox / f"{rid}.result.json", res)
