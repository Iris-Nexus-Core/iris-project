"""Live intake for the thread holder demon (phase one; Drayden's go on app call b889e97c, Dec 5, 2026 ~5:41 PM MST).
Design: /workspace/iris/ai-memory/design/Thread_Catcher_Intake_Design_2026-12-05.md (see its build note).

Sources, both read-only to the demon, tailed by byte cursor (state/intake_cursor.json):
  capture : /workspace/voice-monitor/live-capture/day-*.jsonl, written by the already-running voice_monitor.py from the
            local search index within ~3 s of each message: the call agent's relayed lines ("the call: ..."), Iris's
            written replies on the call, wrap-ups and end-of-call notices. This is the REAL passive source. No call id
            (the index has none) and no literal words (relay lines are the call agent's account, not his words).
  tap     : state/tap_spool.jsonl, written only by `tap.py add` (Iris's own per-turn CLI call; optional, carries the call
            id). Same message from both sources -> one line; the second becomes an alias (warm/aliases.json).
Per tick: read complete new lines -> validate (bad rows -> state/quarantine.jsonl, cursor moves past) -> dedupe on key
and alias -> hold HOLDBACK_S -> sort (time, seq) -> WAL 'intake' (fsync, size before) -> one append + fsync -> WAL 'done'
-> cursor. Crash recovery: an 'intake' with no 'done' is truncated back to its recorded size and aborted; the cursor
never moved, so the rows land again on the next tick (keys make it idempotent).
Never writes the chain, packet, epicenter or chat archive. No model, no API, no network.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import common as C
import warm_thread as WT

HOLDBACK_S = 1.5            # open question 2: kept (default); absorbs near-simultaneous rows before sorting
INTAKE_POLL_S = 1.0
ALIAS_WINDOW_S = 900        # same role + same text within 15 min across capture/tap = one message
SUPERSEDE_ENABLED = True    # open question 4 (Drayden's go, call 88d947f4, ~6:28 PM MST): official call-file turns land as
                            # fidelity "literal" and supersede the matching relay rows by alias (callfiles.py). Append-only.
MAX_TEXT = 20000
ROLES = {"drayden", "drayden_via_call_agent", "iris", "voice_service"}
KINDS = {"relay", "wrapup", "reply", "end", "turn"}   # "turn": a literal call-file turn (callfiles.py)
MONITOR_PID = Path("/workspace/voice-monitor/monitor.pid")

_MARKS_BOTH = {
    "teaching_moment": re.compile(r"\bteaching moment", re.I),
    "go_ahead": re.compile(r"\bgo[- ]ahead\b|\bapproved?\b|\bgreen light\b|\byou have my ok\b", re.I),
    "decision": re.compile(r"\bdecid(?:ed|es|e)\b|\bdecision\b", re.I),
    "remember_this": re.compile(r"\bremember this\b|\bdon'?t forget\b|\bdo not forget\b", re.I),
}
_MARKS_IRIS = {
    "commitment": re.compile(r"\bI'll\b|\bI will\b|\bI'm going to\b", re.I),
    "self_correction": re.compile(r"\bcorrection\b|\bI was wrong\b|\bI misspoke\b|\bI got that wrong\b", re.I),
}


def landing_ext(text: str, role: str, fidelity: str) -> dict:
    """Demon-side landing markers; leaves the core importance fields alone. Iris's lines are eligible too
    (importance.py scores her lines None by design)."""
    marks = [k for k, rx in _MARKS_BOTH.items() if rx.search(text)]
    if role == "iris":
        marks += [k for k, rx in _MARKS_IRIS.items() if rx.search(text)]
    return {"speaker": role, "fidelity": fidelity, "markers": marks, "rules": "intake.landing_ext v1 (word markers)"}


def fidelity_of(row: dict) -> str:
    if row["kind"] in ("relay", "wrapup"):
        return "relay"                    # the call agent's account of Drayden's words
    if row["kind"] == "reply":
        return "written"                  # Iris's sent text; the voice's spoken words are not visible on the box
    return "notice"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def norm_sha(text: str) -> str:
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()[:16]


def _epoch(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp()
    except Exception:
        return 0.0


def tap_row(d: dict, i: int) -> dict | None:
    if d.get("type") != "tap":
        return None
    role = d.get("speaker")
    kind = "reply" if role == "iris" else "relay"
    return {"key": f"tap:{str(d.get('tap_id'))[:16]}", "time": WT._iso_from_capture(d.get("time") or ""),
            "time_src": d.get("time"), "surface": "call", "role": role,
            "speaker_raw": "tap.py add (Iris's own per-turn call)", "kind": kind, "text": d.get("text") or "",
            "_scored_as": "Iris" if role == "iris" else "Drayden",
            "source": {"file": str(C.TAP_SPOOL), "line": i + 1, "tap_id": d.get("tap_id"), "seq": None,
                       "call_id": d.get("call_id"), "entry_id": None}}


def validate(r: dict) -> str | None:
    for k in ("key", "time", "surface", "role", "kind", "text", "source"):
        if k not in r or r[k] in (None, ""):
            return f"missing {k}"
    if not isinstance(r["text"], str) or not (1 <= len(r["text"]) <= MAX_TEXT):
        return "text length out of range"
    if "\x00" in r["text"]:
        return "NUL in text"
    if r["role"] not in ROLES or r["kind"] not in KINDS or r["surface"] != "call":
        return f"bad role/kind/surface {r['role']}/{r['kind']}/{r['surface']}"
    t = _epoch(r["time"])
    if not t or t > time.time() + 300 or t < time.time() - 86400 * (WT.CAPTURE_DAYS + 1):
        return "implausible time"
    return None


def recover_wal() -> list:
    """Unfinished 'intake' / 'reconcile_append' entries: truncate the warm thread back to the recorded size, abort."""
    out = []
    for e in C.wal_unfinished(("intake", "reconcile_append", "callfile_intake")):
        size = C.WARM.stat().st_size if C.WARM.exists() else 0
        cut = 0
        if C.WARM.exists() and size > int(e["size_before"]):
            cut = size - int(e["size_before"])
            C.truncate_fsync(C.WARM, int(e["size_before"]))
        C.wal_append("abort", {"ref": e["seq"], "why": "crash before done; rows re-land from the cursor",
                               "truncated_bytes": cut})
        out.append({"ref": e["seq"], "op": e["op"], "truncated_bytes": cut})
    if out:
        C.log("intake_recovered", entries=out)
    return out


class Intake:
    def __init__(self):
        lines = WT.read_live()
        self.keys = {r["key"] for r in lines}
        self.max_n = max((r.get("n") or 0 for r in lines), default=0)
        self.hist = [r["text"] for r in lines if r.get("role") in ("drayden", "drayden_via_call_agent")][-WT.HISTORY:]
        self.recent = deque(maxlen=400)       # (role, norm_sha, key, epoch) of landed call lines, for alias matching
        for r in lines[-400:]:
            if r.get("surface") == "call":
                self.recent.append((r["role"], norm_sha(r["text"]), r["key"], _epoch(r["time"])))
        self.last_t = max((_epoch(r["time"]) for r in lines if r.get("landed") == "live"), default=0.0)
        al = C.read_json(C.ALIASES, {}) or {}
        self.aliases = al.get("aliases", {}) if isinstance(al.get("aliases"), dict) else {}
        cur = C.read_json(C.INTAKE_CURSOR, None)
        if not cur:
            today = f"day-{datetime.now().strftime('%Y-%m-%d')}.jsonl"
            cur = {"capture": {"file": today, "offset": 0}, "tap": {"offset": 0},
                   "init": f"{C.now_s()}: started at the top of today's capture; keys dedupe rows already landed"}
        self.cursor = cur
        self.read = {"capture": dict(cur["capture"]), "tap": dict(cur["tap"])}
        self.held: dict[str, dict] = {}       # key -> {"row", "first", "src", "pos"}
        self.stats = {"landed": 0, "dup": 0, "alias": 0, "quarantined": 0, "late": 0, "ticks": 0}
        self.retro = WT.load_retro()

    # ------------------------------------------------------------- reading
    @staticmethod
    def _complete_lines(path: Path, offset: int):
        """Yield (line_text, pos_before, pos_after) for complete lines after offset; a torn last line waits."""
        if not path.exists():
            return
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
        end = data.rfind(b"\n")
        if end < 0:
            return
        pos = offset
        for raw in data[:end + 1].split(b"\n")[:-1]:
            yield raw.decode("utf-8", errors="replace"), pos, pos + len(raw) + 1
            pos += len(raw) + 1

    def _quarantine(self, raw: str, why: str, src: str, pos):
        C.append_fsync(C.QUARANTINE, {"at": C.now_s(), "src": src, "pos": pos, "reason": why, "raw": raw[:4000]})
        self.stats["quarantined"] += 1

    def _consider(self, r: dict, src: str, pos):
        why = validate(r)
        if why:
            self._quarantine(json.dumps(r, ensure_ascii=False)[:4000], why, src, pos)
            return
        if r["key"] in self.keys or r["key"] in self.held or r["key"] in self.aliases:
            self.stats["dup"] += 1
            return
        ns, t = norm_sha(r["text"]), _epoch(r["time"])
        cands = list(self.recent) + [(h["row"]["role"], norm_sha(h["row"]["text"]), k, _epoch(h["row"]["time"]))
                                     for k, h in self.held.items()]
        for role, sh, key, et in cands:
            src_other = key.split(":", 1)[0]
            if role == r["role"] and sh == ns and abs(et - t) <= ALIAS_WINDOW_S and src_other != r["key"].split(":", 1)[0]:
                self.register_alias(r["key"], key, "same message from the other source (capture/tap)")
                self.stats["alias"] += 1
                return
        self.held[r["key"]] = {"row": r, "first": time.time(), "src": src, "pos": pos}

    def register_alias(self, alias_key: str, landed_key: str, reason: str):
        """Alias hook. Capture<->tap duplicates, and (active since Dec 5, 2026) a literal call-file turn pointing at the
        relay row it supersedes. First counted wins for map bumps; nothing is rewritten or removed."""
        self.aliases[alias_key] = landed_key
        self._write_aliases({alias_key: reason})

    def register_aliases(self, pairs: dict, reason: str):
        """Batch alias write (one atomic file write). Used by the call-files supersede: literal key -> relay key."""
        if not pairs:
            return
        self.aliases.update(pairs)
        self._write_aliases({k: reason for k in list(pairs)[:5]})

    def _write_aliases(self, reasons_last: dict):
        C.write_json(C.ALIASES, {"note": "alias key -> landed key. capture<->tap duplicates, and (call-files supersede) "
                                         "literal call-file turn key -> the relay/wrap-up row it supersedes; see "
                                         "warm/supersedes.json. Nothing is rewritten or removed; first counted wins.",
                                 "supersede_enabled": SUPERSEDE_ENABLED, "aliases": self.aliases,
                                 "reasons_last": reasons_last, "updated_at": C.now_s()})

    def _read_capture(self):
        cur = self.read["capture"]
        files = sorted(p.name for p in C.CAPTURE.glob("day-*.jsonl") if p.name >= cur["file"])
        for name in files:
            if name != cur["file"]:
                cur["file"], cur["offset"] = name, 0
            path = C.CAPTURE / name
            for raw, pb, pa in self._complete_lines(path, cur["offset"]):
                cur["offset"] = pa
                try:
                    d = json.loads(raw)
                except Exception:
                    self._quarantine(raw, "bad json", "capture", [name, pb])
                    continue
                r = self._cap_row(d, path, raw, pb)
                if r and r.get("_bad"):
                    self._quarantine(raw, r["_bad"], "capture", [name, pb])
                elif r:
                    self._consider(r, "capture", (name, pb))

    @staticmethod
    def _cap_row(d, path, raw, pb):
        if d.get("type") == "item" and str(d.get("text") or "").strip() and not d.get("entry_id"):
            return {"_bad": "capture item without entry_id (left to the reconciler)"}
        r = WT.capture_row(d, path, 0)
        if r:
            r["source"]["line"] = None
            r["source"]["byte"] = pb
        return r

    def _read_tap(self):
        cur = self.read["tap"]
        for raw, pb, pa in self._complete_lines(C.TAP_SPOOL, cur["offset"]):
            cur["offset"] = pa
            try:
                d = json.loads(raw)
            except Exception:
                self._quarantine(raw, "bad json", "tap", pb)
                continue
            r = tap_row(d, 0)
            if r:
                r["source"]["byte"] = pb
                self._consider(r, "tap", ("", pb))
            else:
                self._quarantine(raw, "not a tap row", "tap", pb)

    # ------------------------------------------------------------- landing
    def _score(self, r: dict) -> dict:
        s = WT.IMP.score(r["text"], r.pop("_scored_as"), self.hist[-WT.HISTORY:])
        r["weight"] = {"level": s["level"], "kinds": s["kinds"], "weight": s["weight"], "label": s["label"],
                       "rules": "core/importance.py score() at landing"}
        r["text_sha"] = WT.text_sha(r["text"])
        e = (self.retro.get("entries") or {}).get(r["key"])
        if e and e.get("text_sha") == r["text_sha"]:
            r["weight"]["retro"] = {"score": e.get("score"), "reasons": e.get("reasons") or [],
                                    "seeded_at": e.get("seeded_at"), "by": e.get("by")}
        fid = fidelity_of(r)
        r["fidelity"] = fid
        r["landing_ext"] = landing_ext(r["text"], r["role"], fid)
        return r

    def append_rows(self, rows: list[dict], op: str, extra: dict | None = None) -> list[dict]:
        """WAL -> one append + fsync -> done. Rows must already carry weight/text_sha (or '_scored_as' to score now)."""
        if not rows:
            return []
        out = []
        for r in rows:
            if "_scored_as" in r:
                self._score(r)
            self.max_n += 1
            r["n"] = self.max_n
            if r.get("role") in ("drayden", "drayden_via_call_agent") and r.get("kind") != "turn":
                self.hist.append(r["text"])    # literal turns are their own layer; keeps live == rebuild scoring for capture rows
            out.append(r)
        size_before = C.WARM.stat().st_size if C.WARM.exists() else 0
        bsha = hashlib.sha256("|".join(f"{r['key']}:{r['text_sha']}" for r in out).encode()).hexdigest()[:16]
        seq = C.wal_append(op, {"keys": [r["key"] for r in out][:200], "count": len(out), "size_before": size_before,
                                "batch_sha": bsha, "n_from": out[0]["n"], "n_to": out[-1]["n"], **(extra or {})})
        if os.environ.get("TH_TEST_CRASH_AFTER_APPEND") == op:     # tests only: simulate a kill between append and done
            C.append_lines_fsync(C.WARM, out)
            os._exit(9)
        nbytes = C.append_lines_fsync(C.WARM, out)
        C.wal_append("done", {"ref": seq, "bytes": nbytes, "batch_sha": bsha})
        for r in out:
            self.keys.add(r["key"])
            if r["surface"] == "call":
                self.recent.append((r["role"], norm_sha(r["text"]), r["key"], _epoch(r["time"])))
        return out

    def _commit_cursor(self):
        cap = dict(self.read["capture"])
        tap = dict(self.read["tap"])
        for h in self.held.values():           # never commit past a row that has not landed yet
            if h["src"] == "capture":
                f, pb = h["pos"]
                if (f, pb) < (cap["file"], cap["offset"]):
                    cap = {"file": f, "offset": pb}
            else:
                tap["offset"] = min(tap["offset"], h["pos"][1])
        self.cursor = {"capture": cap, "tap": tap, "init": self.cursor.get("init"), "committed_at": C.now_s()}
        C.write_json(C.INTAKE_CURSOR, self.cursor)

    def poll(self, force: bool = False) -> list[dict]:
        """One tick. force=True releases everything held (used right before a reconcile)."""
        self.stats["ticks"] += 1
        self._read_capture()
        self._read_tap()
        now = time.time()
        ready = [k for k, h in self.held.items() if force or now - h["first"] >= HOLDBACK_S]
        rows = [self.held[k]["row"] for k in ready]
        rows.sort(key=lambda r: (_epoch(r["time"]), r["source"].get("seq") or 0, r["key"]))
        for r in rows:
            r["landed"] = "live"
            r["landed_at"] = C.now_s()
            t = _epoch(r["time"])
            if t < self.last_t:
                r["late"] = True               # arrived after a later line had landed; append order is never rewritten
                self.stats["late"] += 1
            self.last_t = max(self.last_t, t)
        landed = self.append_rows(rows, "intake", {"source": "live intake"}) if rows else []
        for k in ready:
            self.held.pop(k, None)
        if landed or force or self.stats["ticks"] % 30 == 1:
            self._commit_cursor()
        self.stats["landed"] += len(landed)
        return landed

    def status(self) -> dict:
        mon = C.read_pid(MONITOR_PID)
        mon_ok = bool(mon and C.proc_state(mon) not in (None, "Z"))
        return {"status": "ok" if mon_ok else "degraded: voice_monitor not running (capture source idle)",
                "held": len(self.held), "stats": dict(self.stats), "cursor": self.cursor,
                "aliases": len(self.aliases), "monitor_pid": mon, "monitor_alive": mon_ok}
