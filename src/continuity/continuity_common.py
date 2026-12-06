#!/usr/bin/env python3
"""Shared paths, guarded writes and call ordering for the continuity layer.

Owner: Drayden (the owner). Built by Iris at his direction, call 752fb9e4,
Tuesday, November 17, 2026. See jobs/continuity/BUILD_NOTES.md.

Every write made by the continuity scripts goes through safe_write(), which refuses:
  * any path outside the continuity allowlist (Iris's own working files),
  * any core identity file listed in ai-memory/core_files_manifest.json,
  * anything under ai-memory/transcripts/ (raw transcripts, MANIFEST, SUMMARIES),
  * any text larger than the cap given for that file.
The previous version of every file is kept as <file>.prev before it is replaced.

CONTINUITY_ROOT (environment) points the scripts at another tree; the tests use it.
"""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import hashlib, json, os, re
from datetime import datetime
from pathlib import Path

ROOT = Path(os.environ.get("CONTINUITY_ROOT", str(PROJECT_ROOT)))
MEM = ROOT / "ai-memory"
HOT = MEM / "hot"
TRANSCRIPTS = MEM / "transcripts"
MANIFEST = TRANSCRIPTS / "MANIFEST.jsonl"
SUMMARIES = TRANSCRIPTS / "summaries" / "SUMMARIES.md"
CORE_MANIFEST = MEM / "core_files_manifest.json"

FLAG = HOT / "last_call_closed.json"
TOPICS = MEM / "topics_index.json"
GOALS = HOT / "standing_goals.md"
WEIGHTS = MEM / "memory_weights.json"
FOCUS = HOT / "memory_focus.md"
REACH = HOT / "reach_notes.md"
RUNS = MEM / "continuity_runs.jsonl"
PRESENT = HOT / "present_shape.md"

# Iris's own working files: the only places the continuity scripts may write.
# standing_goals.md is deliberately absent: it is Drayden's file (seeded once by hand).
ALLOW = {FLAG, TOPICS, WEIGHTS, FOCUS, REACH, RUNS}

CALL_ID_RE = re.compile(r"\bcall ([0-9a-f]{8})\b")
LOG_RE = re.compile(r"call-(\d{4}-\d{2}-\d{2})-(\d{2})\.txt")
STAMP_FMT = "%Y-%m-%d %I:%M:%S %p"


class Refused(SystemExit):
    pass


def now():
    return datetime.now().astimezone()


def iso(dt=None):
    return (dt or now()).isoformat(timespec="seconds")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def core_paths():
    """Absolute paths of core identity files (manifest entries plus their box copies)."""
    out = set()
    if CORE_MANIFEST.exists():
        d = json.loads(CORE_MANIFEST.read_text(encoding="utf-8"))
        for f in d.get("files", []):
            name = f.get("name")
            if name:
                out.add((MEM / name).resolve())
            if f.get("box_path"):
                out.add(Path(f["box_path"]).resolve())
            for c in f.get("copies", []):
                if c.get("location") == "box" and c.get("path"):
                    out.add(Path(c["path"]).resolve())
    return out


def check_target(path):
    p = Path(path).resolve()
    if p in core_paths():
        raise Refused(f"REFUSED: {p} is a core identity file; changes wait for Drayden (core_gate).")
    try:
        p.relative_to(TRANSCRIPTS.resolve())
        raise Refused(f"REFUSED: {p} is under transcripts/ (raw transcripts and SUMMARIES are never written here).")
    except ValueError:
        pass
    if p not in {a.resolve() for a in ALLOW}:
        raise Refused(f"REFUSED: {p} is not one of Iris's continuity working files.")
    return p


def safe_write(path, text, cap):
    """Write text to an allowlisted working file, keeping <file>.prev; refuse over cap."""
    p = check_target(path)
    data = text.encode("utf-8")
    if len(data) > cap:
        raise Refused(f"REFUSED: {p.name} would be {len(data)} bytes (> cap {cap}). Nothing written.")
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        p.with_name(p.name + ".prev").write_bytes(p.read_bytes())
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return len(data)


def safe_append(path, line, cap):
    p = check_target(path)
    data = (line.rstrip("\n") + "\n").encode("utf-8")
    size = p.stat().st_size if p.exists() else 0
    if size + len(data) > cap:
        raise Refused(f"REFUSED: {p.name} would exceed cap {cap}. Nothing appended.")
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "ab") as f:
        f.write(data)
    return size + len(data)


def parse_stamp(s):
    """'2026-11-17 12:33:47 AM MST' -> aware datetime in the box zone (MST, UTC-7)."""
    if not s:
        return None
    s = s.strip()
    s = re.sub(r"\s+[A-Z]{3,4}$", "", s)
    try:
        dt = datetime.strptime(s, STAMP_FMT)
    except ValueError:
        try:
            return datetime.fromisoformat(s).astimezone()
        except ValueError:
            return None
    return dt.astimezone()


def finals():
    """Secured final calls from MANIFEST, oldest first: [{name, start, end, call_start, call_end}]."""
    rows, seen = [], set()
    if MANIFEST.exists():
        for line in MANIFEST.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("kind") not in ("final", "variant") or r["name"] in seen:
                continue
            if not LOG_RE.fullmatch(r["name"]):
                continue
            seen.add(r["name"])
            rows.append({"name": r["name"], "call_start": r.get("call_start"), "call_end": r.get("call_end"),
                         "start": parse_stamp(r.get("call_start")), "end": parse_stamp(r.get("call_end"))})
    rows.sort(key=lambda r: (r["start"].timestamp() if r["start"] else 0, r["name"]))
    return rows


def calls_since(when, rows=None):
    """Number of secured calls that started after `when` (the calls separating it from now)."""
    rows = finals() if rows is None else rows
    return sum(1 for r in rows if r["start"] and r["start"] > when)


def summary_blocks():
    """SUMMARIES.md blocks: [{name, start, end, call_id, text}] in file order (read-only)."""
    if not SUMMARIES.exists():
        return []
    text = SUMMARIES.read_text(encoding="utf-8")
    out = []
    parts = re.split(r"^## (\S+) \| (.+?) to (.+?)$", text, flags=re.M)
    for i in range(1, len(parts) - 3, 4):
        name, start, end, body = parts[i], parts[i + 1].strip(), parts[i + 2].strip(), parts[i + 3]
        m = CALL_ID_RE.search(body[:1500])
        out.append({"name": name, "start": start, "end": end, "call_id": m.group(1) if m else None, "text": body})
    return out
