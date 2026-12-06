#!/usr/bin/env python3
"""Dual-axis context map: anchor points in archived raw transcripts.

Each entry is a pointer into raw text and never a substitute for it.
Answers come from opening the referenced lines. Lookup is by moment,
by topic (or alt phrasing), or both. When several entries match, rank:
  personal, disagreement, decision, correction, open_thread, callback;
then recency (newer first).

Files:
  /workspace/iris/ai-memory/hot/context_map.json          hot portion, <= 4 KB
  /workspace/iris/ai-memory/hot/context_map_archive.jsonl overflow, append-only, never deleted

Commands (end of call, after the raw transcript is secured):
  context_map.py add --moment T --topic "..." --file NAME --lines N-M --anchor "verbatim"
      [--id ID] [--alt "phrasing"]... [--t0 STAMP] [--t1 STAMP] [--sha256 HEX]
      Refuses unless the anchor appears verbatim in the secured archived file
      and the file hash matches (computed on add; --sha256, if passed, must match).
  context_map.py find [--moment T] [--topic WORD] [free text...]
  context_map.py verify           re-check hash + anchor at/near lines; set mismatch (never edits the anchor)
  context_map.py rebuild-check    confirm every anchor still occurs in its raw file
  context_map.py show [id]
  context_map.py archive-old      append oldest hot entries to the jsonl until hot <= 4 KB
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HOT = Path(f"{PROJECT_ROOT}/ai-memory/hot")
RAW = Path(f"{PROJECT_ROOT}/ai-memory/transcripts/raw")
MAP = HOT / "context_map.json"
ARCHIVE = HOT / "context_map_archive.jsonl"
LIMIT = 4096
NEAR = 15
PRIORITY = ["personal", "disagreement", "decision", "correction", "open_thread", "callback"]
MOMENTS = set(PRIORITY)
STAMP_RE = re.compile(r"^(20\d{2}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M [A-Z]{2,4})\b")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="minutes")


def resolve(name: str) -> Path:
    given = Path(name)
    candidates = []
    if given.is_absolute() and given.is_file():
        return given
    base = given.name
    candidates += [RAW / base, RAW / "partial" / base, RAW / given, RAW / "partial" / given]
    if not given.is_absolute():
        candidates.append(Path(f"{PROJECT_ROOT}/ai-memory/transcripts") / given)
    for c in candidates:
        if c.is_file():
            return c
    hits = [p for p in RAW.rglob(base) if p.is_file()]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise SystemExit(f"REFUSED: {base} matches more than one archived file: {hits}")
    raise SystemExit(f"REFUSED: archived raw file not found: {name}")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def parse_lines(spec: str) -> list[int]:
    s = spec.replace(":", "-").strip()
    if "-" in s:
        a, b = s.split("-", 1)
        start, end = int(a), int(b)
    else:
        start = end = int(s)
    if start < 1 or end < start:
        raise SystemExit(f"REFUSED: bad --lines {spec}")
    return [start, end]


def stamp_of(line: str) -> str | None:
    m = STAMP_RE.match(line)
    return m.group(1) if m else None


def find_anchor(lines: list[str], anchor: str, start: int | None = None, end: int | None = None, near: int = NEAR):
    """Return 1-based line of the first verbatim hit, preferring the cited range, then nearby, then anywhere."""
    if not anchor:
        return None, "empty"
    n = len(lines)

    def in_span(a, b):
        lo = max(1, a)
        hi = min(n, b)
        for i in range(lo, hi + 1):
            if anchor in lines[i - 1]:
                return i
        return None

    if start is not None and end is not None:
        hit = in_span(start, end)
        if hit:
            return hit, "range"
        hit = in_span(start - near, end + near)
        if hit:
            return hit, "near"
    hit = in_span(1, n)
    if hit:
        return hit, "file"
    return None, "missing"


def _normalize(e: dict) -> dict:
    e.setdefault("mismatch", False)
    e.setdefault("alts", [])
    return e


def load_hot() -> dict:
    if MAP.exists():
        d = json.loads(MAP.read_text(encoding="utf-8"))
    else:
        d = {"table": "context_map", "entries": []}
    d["entries"] = [_normalize(e) for e in d.get("entries") or []]
    d["priority"] = PRIORITY
    return d


def load_archive() -> list[dict]:
    if not ARCHIVE.exists() or ARCHIVE.stat().st_size == 0:
        return []
    out = []
    for line in ARCHIVE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(_normalize(json.loads(line)))
    return out


def all_entries() -> list[dict]:
    return list(load_hot().get("entries") or []) + load_archive()


def encoded(d: dict) -> bytes:
    d = dict(d)
    d.pop("priority", None)  # constant, documented in the tool and HOT_START
    d["table"] = "context_map"
    d["updated"] = now_iso()
    slim = []
    for e in d.get("entries") or []:
        e = dict(e)
        if not e.get("mismatch"):
            e.pop("mismatch", None)
        slim.append(e)
    d["entries"] = slim
    return (json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def backup_prev(path: Path) -> None:
    if path.exists():
        path.with_name(path.name + ".prev").write_bytes(path.read_bytes())


def dump_hot(d: dict, *, allow_over: bool = False) -> int:
    text = encoded(d)
    n = len(text)
    if n > LIMIT and not allow_over:
        raise SystemExit(
            f"REFUSED: context_map.json would be {n} bytes (> {LIMIT}). "
            "Shorten an entry or run: python3 /workspace/iris/core/context_map.py archive-old"
        )
    HOT.mkdir(parents=True, exist_ok=True)
    backup_prev(MAP)
    MAP.write_bytes(text)
    return n


def append_archive(entries: list[dict]) -> None:
    if not entries:
        return
    backup_prev(ARCHIVE) if ARCHIVE.exists() else None
    with ARCHIVE.open("a", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n")


def next_id(existing: list[dict]) -> str:
    nums = []
    for e in existing:
        m = re.fullmatch(r"cm(\d+)", str(e.get("id", "")))
        if m:
            nums.append(int(m.group(1)))
    return f"cm{max(nums, default=0) + 1:02d}"


def recency_key(e: dict) -> str:
    return e.get("t1") or e.get("t0") or ""


def rank_key(e: dict):
    try:
        pri = PRIORITY.index(e.get("moment"))
    except ValueError:
        pri = len(PRIORITY)
    return (pri, recency_key(e) == "", recency_key(e))


def ranked(entries: list[dict]) -> list[dict]:
    # personal first ... then recency (newer first). Timestamps sort poorly as
    # 12-hour strings, so prefer ISO-like fallbacks already in t0/t1 (they are
    # "YYYY-MM-DD h:mm:ss AM/PM TZ"). Parse when possible.
    def key(e):
        try:
            pri = PRIORITY.index(e.get("moment"))
        except ValueError:
            pri = len(PRIORITY)
        return (pri, -_epoch(recency_key(e)))
    return sorted(entries, key=key)


def _epoch(stamp: str) -> float:
    if not stamp:
        return 0.0
    s = stamp.strip().replace("Z", "+0000")
    # stamps in the logs use an unpadded hour: "2026-11-13 1:48:48 PM MST"
    s = re.sub(r"^(\d{4}-\d{2}-\d{2} )(\d):", r"\g<1>0\2:", s)
    for fmt in (
        "%Y-%m-%d %I:%M:%S %p MST",
        "%Y-%m-%d %I:%M:%S %p MDT",
        "%Y-%m-%d %I:%M:%S %p %Z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M%z",
    ):
        try:
            return datetime.strptime(s, fmt).timestamp()
        except ValueError:
            continue
    return 0.0


def fmt(e: dict) -> str:
    lines = e.get("lines") or []
    if len(lines) == 2 and lines[0] == lines[1]:
        loc = f"{e.get('file')}:{lines[0]}"
    elif len(lines) == 2:
        loc = f"{e.get('file')}:{lines[0]}-{lines[1]}"
    else:
        loc = str(e.get("file") or "")
    flag = " MISMATCH" if e.get("mismatch") else ""
    alts = e.get("alts") or []
    alt_s = f"  alts: {', '.join(alts)}\n" if alts else ""
    return (
        f"{e.get('id')} {e.get('moment')}  {e.get('t0') or '?'}  {e.get('topic')}\n"
        f"  {loc}{flag}\n"
        f"{alt_s}"
        f"  anchor: {e.get('anchor')}\n"
        f"  sha256: {e.get('sha256')}  checked {e.get('checked') or '?'}\n"
        f"  -> open these lines in the raw file; do not answer from the snippet"
    )


def cmd_show(id_: str | None) -> int:
    entries = all_entries()
    if id_:
        hits = [e for e in entries if e.get("id") == id_]
        if not hits:
            raise SystemExit(f"no entry {id_}")
        print(fmt(hits[0]))
        return 0
    hot = load_hot()
    print(f"[context_map] updated {hot.get('updated', '?')}  hot {MAP.stat().st_size if MAP.exists() else 0}/{LIMIT} bytes  archive {len(load_archive())} entries")
    print("priority: " + " > ".join(PRIORITY) + ", then recency")
    print("-- hot --")
    for e in ranked(hot.get("entries") or []):
        print("- " + fmt(e).replace("\n", "\n  "))
    arch = load_archive()
    if arch:
        print("-- archive (on demand) --")
        for e in ranked(arch):
            print("- " + fmt(e).replace("\n", "\n  "))
    return 0


def _blob(e: dict) -> str:
    alts = " ".join(e.get("alts") or [])
    return " ".join(
        str(x) for x in (
            e.get("id"), e.get("moment"), e.get("topic"), alts,
            e.get("anchor"), e.get("file"),
        ) if x
    ).lower()


def cmd_find(moment: str | None, topic: str | None, words: list[str]) -> int:
    if moment and moment not in MOMENTS:
        raise SystemExit(f"unknown moment {moment}; one of {', '.join(PRIORITY)}")
    entries = all_entries()
    hits = entries
    if moment:
        hits = [e for e in hits if e.get("moment") == moment]
    if topic:
        t = topic.lower()
        def topic_match(e):
            if t in (e.get("topic") or "").lower():
                return True
            return any(t in (a or "").lower() for a in (e.get("alts") or []))
        hits = [e for e in hits if topic_match(e)]
    q = " ".join(words).strip().lower()
    if q:
        tokens = [tok for tok in re.split(r"\s+", q) if tok]
        def text_match(e):
            blob = _blob(e)
            if q in blob:
                return True
            return all(tok in blob for tok in tokens)
        hits = [e for e in hits if text_match(e)]
    hits = ranked(hits)
    if not hits:
        print("no matches")
        return 0
    print(f"{len(hits)} match(es), ranked personal-first then recency:")
    for e in hits:
        print("- " + fmt(e).replace("\n", "\n  "))
    return 0


def cmd_add(args) -> int:
    if args.moment not in MOMENTS:
        raise SystemExit(f"REFUSED: --moment must be one of {', '.join(PRIORITY)}")
    anchor = args.anchor
    if not anchor or not anchor.strip():
        raise SystemExit("REFUSED: --anchor is required and must be a verbatim snippet from the raw file")
    path = resolve(args.file)
    digest = sha256_of(path)
    if args.sha256 and args.sha256.lower() != digest:
        raise SystemExit(f"REFUSED: --sha256 does not match {path} (have {digest})")
    lines_txt = read_lines(path)
    start = end = None
    if args.lines:
        start, end = parse_lines(args.lines)
        if end > len(lines_txt):
            raise SystemExit(f"REFUSED: --lines {start}-{end} past end of {path.name} ({len(lines_txt)} lines)")
    hit, where = find_anchor(lines_txt, anchor, start, end)
    if hit is None:
        raise SystemExit(f"REFUSED: anchor not found verbatim in {path.name}")
    if start is not None and where == "file":
        raise SystemExit(
            f"REFUSED: anchor found in {path.name} at line {hit}, "
            f"but not at or near lines {start}-{end}"
        )
    if start is None:
        start = end = hit
    t0 = args.t0 or stamp_of(lines_txt[start - 1]) or ""
    t1 = args.t1 or stamp_of(lines_txt[end - 1]) or t0
    d = load_hot()
    existing_all = all_entries()
    eid = args.id or next_id(existing_all)
    if any(e.get("id") == eid for e in existing_all):
        raise SystemExit(f"REFUSED: id {eid} already exists")
    alts = list(args.alt or [])
    entry = {
        "id": eid,
        "moment": args.moment,
        "topic": args.topic,
        "alts": alts,
        "file": path.name,
        "lines": [start, end],
        "t0": t0,
        "t1": t1,
        "anchor": anchor,
        "sha256": digest,
        "checked": now_iso(),
    }
    d.setdefault("entries", []).append(entry)
    n = dump_hot(d, allow_over=True)
    print(f"added {eid} ({n} bytes hot)  {path.name}:{start}-{end}  sha256 {digest[:12]}…")
    if n > LIMIT:
        cmd_archive_old()  # oldest entries move to the archive jsonl; nothing is deleted
    return 0


def _check_one(e: dict) -> tuple[bool, str]:
    """Return (ok, report). ok means hash matches and anchor is at/near the cited lines."""
    try:
        path = resolve(e.get("file") or "")
    except SystemExit as ex:
        return False, str(ex)
    digest = sha256_of(path)
    want = (e.get("sha256") or "").lower()
    lines_rng = e.get("lines") or [None, None]
    start, end = (lines_rng + [None, None])[:2]
    hit, where = find_anchor(read_lines(path), e.get("anchor") or "", start, end)
    problems = []
    if want and digest != want:
        problems.append(f"hash mismatch (file {digest}, map {want})")
    if hit is None:
        problems.append("anchor not found in file")
    elif where == "file":
        problems.append(f"anchor found at line {hit}, not at/near {start}-{end}")
    if problems:
        return False, "; ".join(problems)
    detail = f"ok {path.name}:{hit} ({where}) hash {digest[:12]}…"
    return True, detail


def cmd_verify() -> int:
    d = load_hot()
    arch = load_archive()
    changed = False
    failed = 0
    sections = [("hot", d.get("entries") or []), ("archive", arch)]
    for label, group in sections:
        for e in group:
            ok, detail = _check_one(e)
            e["checked"] = now_iso()
            if not ok:
                if not e.get("mismatch"):
                    changed = True
                e["mismatch"] = True
                failed += 1
                print(f"MISMATCH {e.get('id')} [{label}]: {detail}")
            else:
                if e.get("mismatch"):
                    changed = True
                e["mismatch"] = False
                print(f"OK {e.get('id')} [{label}]: {detail}")
    if changed or True:
        # Always rewrite hot so checked-at is stamped. Archive lines are rewritten
        # only by replacing the file contents (append-only history is preserved
        # via .prev); entries themselves are not deleted.
        dump_hot(d, allow_over=True)
        if arch:
            backup_prev(ARCHIVE)
            ARCHIVE.write_text(
                "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in arch),
                encoding="utf-8",
            )
    if failed:
        print(f"verify: {failed} mismatch(es); anchors were not edited")
        return 1
    print("verify: all entries ok")
    return 0


def cmd_rebuild_check() -> int:
    failed = 0
    for e in all_entries():
        try:
            path = resolve(e.get("file") or "")
        except SystemExit as ex:
            print(f"FAIL {e.get('id')}: {ex}")
            failed += 1
            continue
        hit, where = find_anchor(read_lines(path), e.get("anchor") or "")
        digest = sha256_of(path)
        want = (e.get("sha256") or "").lower()
        hash_ok = (not want) or digest == want
        if hit is None:
            print(f"FAIL {e.get('id')}: anchor not found in {path.name}")
            failed += 1
        elif not hash_ok:
            print(f"FAIL {e.get('id')}: anchor found at line {hit}, but hash does not match")
            failed += 1
        else:
            print(f"OK {e.get('id')}: re-derivable from {path.name}:{hit} ({where})")
    if failed:
        print(f"rebuild-check: {failed} cannot be re-derived from raw text")
        return 1
    print("rebuild-check: every entry can be re-derived from raw text")
    return 0


def cmd_archive_old() -> int:
    d = load_hot()
    entries = list(d.get("entries") or [])
    if not entries:
        print("archive-old: hot map is empty")
        return 0
    # Oldest first (earliest recency) leave the hot file.
    ordered = sorted(entries, key=lambda e: _epoch(recency_key(e)))
    kept = list(ordered)
    moved: list[dict] = []
    def size_of(ents):
        return len(encoded({**d, "entries": ents}))
    if size_of(kept) <= LIMIT and len(encoded({**d, "entries": entries})) <= LIMIT:
        # already under — still normalize write if needed
        n = dump_hot(d)
        print(f"archive-old: already under {LIMIT} ({n} bytes); nothing moved")
        return 0
    # Start from current entries (preserve relative order of what stays)
    current = list(entries)
    while current and len(encoded({**d, "entries": current})) > LIMIT:
        # drop the oldest remaining
        oldest = min(current, key=lambda e: _epoch(recency_key(e)))
        current.remove(oldest)
        moved.append(oldest)
    if not current and moved:
        # even one entry may overflow; keep the newest one in hot and warn
        newest = moved.pop()  # last moved was the newest of the overflow set... actually we moved oldest first
        # recover: put back the last one we removed (the one that still overflowed alone)
        current = [newest]
        print(f"WARNING: a single entry exceeds {LIMIT} bytes; leaving {newest.get('id')} in hot over the cap")
        d["entries"] = current
        append_archive(moved)
        n = dump_hot(d, allow_over=True)
        print(f"archive-old: moved {len(moved)} to {ARCHIVE.name}; hot {n} bytes (OVER)")
        return 0
    d["entries"] = current
    append_archive(moved)
    n = dump_hot(d)
    ids = ", ".join(e.get("id") for e in moved) or "(none)"
    print(f"archive-old: moved {len(moved)} ({ids}) to {ARCHIVE.name}; hot {n} bytes")
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    p = argparse.ArgumentParser(prog="context_map.py", add_help=True)
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("add")
    pa.add_argument("--id")
    pa.add_argument("--moment", required=True)
    pa.add_argument("--topic", required=True)
    pa.add_argument("--alt", action="append", default=[])
    pa.add_argument("--file", required=True)
    pa.add_argument("--lines")
    pa.add_argument("--t0")
    pa.add_argument("--t1")
    pa.add_argument("--anchor", required=True)
    pa.add_argument("--sha256")

    pf = sub.add_parser("find")
    pf.add_argument("--moment")
    pf.add_argument("--topic")
    pf.add_argument("words", nargs="*")

    sub.add_parser("verify")
    sub.add_parser("rebuild-check")
    sub.add_parser("archive-old")

    ps = sub.add_parser("show")
    ps.add_argument("id", nargs="?")

    args = p.parse_args(argv)
    if args.cmd == "add":
        return cmd_add(args)
    if args.cmd == "find":
        return cmd_find(args.moment, args.topic, args.words)
    if args.cmd == "verify":
        return cmd_verify()
    if args.cmd == "rebuild-check":
        return cmd_rebuild_check()
    if args.cmd == "archive-old":
        return cmd_archive_old()
    if args.cmd == "show":
        return cmd_show(args.id)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
