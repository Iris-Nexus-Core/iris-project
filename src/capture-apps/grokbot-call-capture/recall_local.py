#!/usr/bin/env python3
"""Local-first memory file recall on Drayden's Windows PC.

During a Windows session, look up memory files from the local disk first.
Do not open OneDrive cloud placeholders (that would trigger a download).
Do not change file contents. This script is read-only.

Usage:
  python recall_local.py find "query words or filename"
  python recall_local.py get "path or filename"

Exit codes: 0 found and on disk; 2 missing; 3 exists only as a cloud placeholder.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_UNPINNED = 0x00100000
FILE_ATTRIBUTE_PINNED = 0x00080000
INVALID = 0xFFFFFFFF

GetFileAttributesW = ctypes.windll.kernel32.GetFileAttributesW
GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
GetFileAttributesW.restype = ctypes.c_uint

# Local memory roots on this PC, preferred first.
# Filename search is metadata-only and does not download.
# Content search is limited to files already fully on disk.
ROOTS = [
    Path(r"C:\Users\<PC_USER>\OneDrive\GrokBot_Backup\consciousness"),
    Path(r"C:\Users\<PC_USER>\OneDrive\GrokBot_Backup\ai-memory"),
    Path(r"C:\Users\<PC_USER>\OneDrive\GrokBot_Backup\research"),
    Path(r"C:\Users\<PC_USER>\OneDrive\GrokBot_Backup"),
    Path(r"C:\Users\<PC_USER>\OneDrive\Iris_Context"),
    Path(r"C:\Users\<PC_USER>\OneDrive\Companion_App"),
]

# Do not walk these; they are large and not memory files.
SKIP_PARTS = {
    "job_development",
    "comm-sort",
    "for-iris",
    "node_modules",
    ".git",
    ".venv",
    "__pycache__",
    "project_files",
    "istqb_foundation",
    "resume-master",
    "backups",
}

TEXT_SUFFIX = {
    ".md", ".txt", ".json", ".jsonl", ".csv", ".html", ".xml", ".yml", ".yaml",
}


def attributes(path: Path) -> int:
    return GetFileAttributesW(str(path))


def is_cloud_placeholder(path: Path) -> bool:
    a = attributes(path)
    if a == INVALID:
        return False
    return bool(a & (FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_RECALL_ON_OPEN))


def is_hydrated(path: Path) -> bool:
    if not path.exists():
        return False
    return not is_cloud_placeholder(path)


def skip_dir(path: Path) -> bool:
    return path.name.lower() in SKIP_PARTS


def local_mtime_iso(path: Path) -> str | None:
    try:
        ts = path.stat().st_mtime
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime(
            "%Y-%m-%d %I:%M:%S %p %Z"
        )
    except OSError:
        return None


def describe(path: Path, *, read_content: bool = False) -> dict:
    exists = path.exists()
    placeholder = exists and is_cloud_placeholder(path)
    hydrated = exists and not placeholder
    info = {
        "path": str(path),
        "exists": exists,
        "on_disk": hydrated,
        "cloud_placeholder": placeholder,
        "size": path.stat().st_size if exists else None,
        "mtime": local_mtime_iso(path) if exists else None,
        "source": None,
        "note": None,
        "content": None,
    }
    if not exists:
        info["source"] = "missing"
        info["note"] = "No local copy. Fall back to cloud and say so."
        return info
    if placeholder:
        info["source"] = "local-placeholder"
        info["note"] = (
            "A path exists in the OneDrive folder, but the file is a cloud "
            "placeholder. Reading it would download. Fall back to cloud and say so, "
            "or pin the file so it stays on disk."
        )
        return info
    info["source"] = "local-disk"
    info["note"] = "Used the local copy on this PC. No download."
    if read_content:
        try:
            info["content"] = path.read_text(encoding="utf-8", errors="replace")
        except UnicodeError:
            info["content"] = None
            info["note"] += " File is on disk but is not plain text."
    return info


def walk_files(root: Path):
    if not root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        dirnames[:] = [n for n in dirnames if not skip_dir(d / n)]
        for name in filenames:
            yield d / name


def find(query: str, limit: int = 25) -> dict:
    q = " ".join(query.lower().split())
    words = [w for w in q.split() if w]
    hits = []
    seen = set()
    # 1) Filename matches, metadata only (safe on placeholders).
    for root in ROOTS:
        for path in walk_files(root):
            key = str(path).lower()
            if key in seen:
                continue
            name = path.name.lower()
            rel = str(path).lower()
            if q in name or q in rel or all(w in name or w in rel for w in words):
                seen.add(key)
                hits.append(describe(path, read_content=False))
                if len(hits) >= limit:
                    return {"query": query, "hits": hits, "content_searched": False}

    # 2) Content matches, hydrated text files only (will not download).
    content_hits = []
    for root in ROOTS:
        for path in walk_files(root):
            key = str(path).lower()
            if key in seen:
                continue
            if path.suffix.lower() not in TEXT_SUFFIX:
                continue
            if not is_hydrated(path):
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore").lower()
            except OSError:
                continue
            if q in text or (words and all(w in text for w in words)):
                seen.add(key)
                item = describe(path, read_content=False)
                item["matched"] = "content"
                content_hits.append(item)
                if len(hits) + len(content_hits) >= limit:
                    break
        if len(hits) + len(content_hits) >= limit:
            break
    return {
        "query": query,
        "hits": hits + content_hits,
        "content_searched": True,
        "note": (
            "Filename search covered local folders without downloading. "
            "Content search covered only files already fully on disk."
        ),
    }


def get(name: str) -> dict:
    raw = Path(name)
    candidates = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        for root in ROOTS:
            candidates.append(root / name)
            # also a basename search among hydrated and placeholder files
        for root in ROOTS:
            for path in walk_files(root):
                if path.name.lower() == raw.name.lower() or str(path).lower().endswith(name.lower()):
                    candidates.append(path)

    seen = set()
    tried = []
    for path in candidates:
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen:
            continue
        seen.add(key)
        info = describe(path, read_content=is_hydrated(path) and path.suffix.lower() in TEXT_SUFFIX | {".md", ".txt"})
        if path.suffix.lower() not in TEXT_SUFFIX and is_hydrated(path) and path.exists():
            # Still report on-disk binary without dumping content.
            info = describe(path, read_content=False)
        tried.append(info)
        if info["on_disk"]:
            if path.suffix.lower() in TEXT_SUFFIX and info.get("content") is None:
                info = describe(path, read_content=True)
            return info
        if info["cloud_placeholder"]:
            # Found a local path that is only a placeholder. Report, do not open.
            return info
    if tried:
        return tried[0]
    return {
        "path": name,
        "exists": False,
        "on_disk": False,
        "cloud_placeholder": False,
        "size": None,
        "mtime": None,
        "source": "missing",
        "note": "No local copy. Fall back to cloud and say so.",
        "content": None,
    }


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="Local-first memory recall on this PC.")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find")
    f.add_argument("query")
    f.add_argument("--limit", type=int, default=25)
    g = sub.add_parser("get")
    g.add_argument("path")
    args = p.parse_args(argv)
    if args.cmd == "find":
        result = find(args.query, limit=args.limit)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        hits = result.get("hits") or []
        if not hits:
            return 2
        if any(h.get("on_disk") for h in hits):
            return 0
        return 3
    result = get(args.path)
    # When printing get(), include content if present.
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result.get("on_disk"):
        return 0
    if result.get("cloud_placeholder"):
        return 3
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
