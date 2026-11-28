#!/usr/bin/env python3
"""In-call search and the two-hour hot window for captured conversation.

This does not change IrisCall or Grok Bot. It only reads the capture
logs in this folder (logs\\call-YYYY-MM-DD-NN.txt) and writes context
files under context\\.

Hot window:
  At the start of each call, the last two hours of captured conversation
  (your words and Drayden's), by wall-clock timestamp, across however
  many numbered logs that spans. Empty time between calls counts toward
  the two hours. Anything older is cold archive.

In-call search:
  Search the live capture log by keyword or phrase, and return a window
  of turns around each match (what led to it and what came after), not
  a single line. Cold archive is searched only when asked for explicitly
  (--archive or the lookup command).

Usage:
  python call_context.py hot
  python call_context.py search "keyword or phrase"
  python call_context.py lookup "keyword or phrase"
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
LOG_DIR = APP_DIR / "logs"
CONTEXT_DIR = APP_DIR / "context"
HOT_PATH = CONTEXT_DIR / "hot_window.txt"
SEARCH_PATH = CONTEXT_DIR / "last_search.txt"
HOT_HOURS = 2.0
# Surrounding turns for a search hit: what led to it and what came after.
TURNS_BEFORE = 8
TURNS_AFTER = 8

try:
    from zoneinfo import ZoneInfo
    PHOENIX = ZoneInfo("America/Phoenix")
except Exception:
    PHOENIX = timezone(timedelta(hours=-7), "MST")

LINE_RE = re.compile(
    r"^(?P<stamp>\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}:\d{2}\s+(?:AM|PM)\s+\w+)"
    r"\s+(?P<speaker>You|Bot|Them|System):\s+(?P<text>.*)$"
)


def now():
    return datetime.now(PHOENIX)


def parse_stamp(s):
    s = (s or "").strip()
    m = re.match(
        r"(\d{4})-(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2}):(\d{2})\s+(AM|PM)\s+(\w+)",
        s,
        re.I,
    )
    if not m:
        return None
    year, month, day, hour, minute, second, ampm, _tz = m.groups()
    hour = int(hour)
    if ampm.upper() == "AM":
        if hour == 12:
            hour = 0
    else:
        if hour != 12:
            hour += 12
    try:
        return datetime(
            int(year), int(month), int(day), hour, int(minute), int(second),
            tzinfo=PHOENIX,
        )
    except ValueError:
        return None


def format_stamp(dt):
    dt = dt.astimezone(PHOENIX)
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{dt:%Y-%m-%d} {hour}:{dt:%M:%S} {ampm} {dt.tzname() or 'MST'}"


def format_short(dt):
    dt = dt.astimezone(PHOENIX)
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{dt:%Y-%m-%d} {hour}:{dt:%M:%S} {ampm} {dt.tzname() or 'MST'}"


def _normalize(text):
    t = (text or "").lower()
    t = t.replace("'", "'").replace("'", "'")
    t = re.sub(r"[^\w\s]+", " ", t, flags=re.UNICODE)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def list_log_files():
    if not LOG_DIR.exists():
        return []
    files = [p for p in LOG_DIR.glob("call-*.txt") if p.is_file()]
    files.sort(key=lambda p: (p.stat().st_mtime, p.name))
    return files


def parse_log(path):
    """Return a list of turn dicts from one log file."""
    turns = []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return turns
    for lineno, line in enumerate(raw.splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        m = LINE_RE.match(line)
        if not m:
            continue
        stamp = parse_stamp(m.group("stamp"))
        if stamp is None:
            continue
        speaker = m.group("speaker")
        text = m.group("text").rstrip()
        turns.append({
            "stamp": stamp,
            "speaker": speaker,
            "text": text,
            "line": line,
            "path": path,
            "logfile": path.name,
            "lineno": lineno,
        })
    return turns


def all_turns():
    out = []
    for p in list_log_files():
        out.extend(parse_log(p))
    out.sort(key=lambda t: (t["stamp"], t["logfile"], t["lineno"]))
    return out


def current_log_path():
    files = list_log_files()
    if not files:
        return None
    return files[-1]


def current_turns():
    p = current_log_path()
    if not p:
        return []
    return parse_log(p)


def hot_turns(at=None, hours=HOT_HOURS):
    """Turns whose timestamps fall in the last `hours` of wall-clock time.

    Gaps between calls are part of that window; we do not add extra
    talk-time to make up for them.
    """
    at = at or now()
    cutoff = at - timedelta(hours=hours)
    return [t for t in all_turns() if t["stamp"] >= cutoff]


def render_turns(turns, include_source=False):
    lines = []
    last_file = None
    for t in turns:
        if include_source and t["logfile"] != last_file:
            lines.append(f"# --- {t['logfile']} ---")
            last_file = t["logfile"]
        lines.append(f"{format_stamp(t['stamp'])}  {t['speaker']}: {t['text']}")
    return "\n".join(lines)


def build_hot_window_text(at=None, hours=HOT_HOURS):
    at = at or now()
    cutoff = at - timedelta(hours=hours)
    turns = hot_turns(at=at, hours=hours)
    sources = []
    seen = set()
    for t in turns:
        if t["logfile"] not in seen:
            seen.add(t["logfile"])
            sources.append(t["logfile"])
    header = [
        "# Hot window - captured conversation from the last two hours",
        f"# Window: {format_short(cutoff)} through {format_short(at)}",
        "# This is wall-clock time. Empty time between calls counts toward",
        "# these two hours. Anything older is cold archive, reached only",
        "# by an explicit lookup.",
        f"# Sources: {', '.join(sources) if sources else '(none)'}",
        f"# Turns: {len(turns)}",
        "# Speakers: You is Drayden, Bot (or Them) is the other side of the call.",
        "# Use this block as context before anything else in the call.",
        "",
    ]
    if not turns:
        header.append(
            "# No captured conversation falls inside this two-hour window."
        )
        header.append("")
        return "\n".join(header)
    body = render_turns(turns, include_source=len(sources) > 1)
    return "\n".join(header) + body + "\n"


def _atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path


def write_hot_window(at=None, hours=HOT_HOURS, path=None):
    path = Path(path) if path else HOT_PATH
    text = build_hot_window_text(at=at, hours=hours)
    _atomic_write(path, text)
    return path, text


def load_hot_window(path=None):
    path = Path(path) if path else HOT_PATH
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def _query_matches(turn, query_norm, words):
    hay = _normalize(turn["text"])
    if not query_norm:
        return 0
    if query_norm in hay:
        return 2  # phrase hit
    if words and all(w in hay for w in words):
        return 1  # all words, not necessarily in order
    return 0


def _merge_windows(windows):
    """Merge overlapping or adjacent turn windows. Each item is (start, end, hits)."""
    if not windows:
        return []
    windows = sorted(windows, key=lambda w: (w[0], w[1]))
    merged = [list(windows[0])]
    for start, end, hits in windows[1:]:
        prev = merged[-1]
        if start <= prev[1] + 1:
            prev[1] = max(prev[1], end)
            prev[2].extend(hits)
        else:
            merged.append([start, end, list(hits)])
    return [(a, b, c) for a, b, c in merged]



def _expand_to_exchange(turns, start, end, hit_index, max_extra=10):
    """Grow a window so the other speaker is included on both sides of a hit.

    Whisper often splits one thought into many short You lines, which would
    otherwise eat the whole after-window and drop the reply.
    """
    if not turns:
        return start, end
    hit_speaker = turns[hit_index]["speaker"]

    def is_other(j):
        s = turns[j]["speaker"]
        return s != hit_speaker and s != "System"

    has_after = any(is_other(j) for j in range(hit_index + 1, end + 1))
    extra = 0
    while not has_after and end < len(turns) - 1 and extra < max_extra:
        end += 1
        extra += 1
        if is_other(end):
            has_after = True

    has_before = any(is_other(j) for j in range(start, hit_index))
    extra = 0
    while not has_before and start > 0 and extra < max_extra:
        start -= 1
        extra += 1
        if is_other(start):
            has_before = True

    def consume_full_reply(from_index, toward_end=True):
        # Include consecutive turns from the same other speaker so a split
        # reply is not cut after its first short line.
        j = from_index
        step = 1 if toward_end else -1
        bound = len(turns) if toward_end else -1
        while j != bound and not is_other(j):
            j += step
        if j == bound or not is_other(j):
            return from_index
        speaker = turns[j]["speaker"]
        k = j
        while 0 <= k + step < len(turns) and turns[k + step]["speaker"] == speaker:
            k += step
        return k

    if has_after:
        end = max(end, consume_full_reply(hit_index + 1, True))
    if has_before:
        start = min(start, consume_full_reply(hit_index - 1, False))
    return start, end


def search_turns(query, turns, before=TURNS_BEFORE, after=TURNS_AFTER):
    query_norm = _normalize(query)
    words = [w for w in query_norm.split() if w]
    hits = []
    for i, t in enumerate(turns):
        score = _query_matches(t, query_norm, words)
        if score:
            hits.append((i, score, t))
    if not hits:
        return [], []
    windows = []
    for i, score, t in hits:
        start = max(0, i - before)
        end = min(len(turns) - 1, i + after)
        start, end = _expand_to_exchange(turns, start, end, i)
        windows.append((start, end, [(i, score, t)]))
    merged = _merge_windows(windows)
    slices = []
    for start, end, whits in merged:
        slices.append({
            "start": start,
            "end": end,
            "turns": turns[start : end + 1],
            "hits": whits,
        })
    return slices, hits


def build_search_text(query, current_only=True, archive=False):
    q = (query or "").strip()
    if archive:
        turns = all_turns()
        scope = "all captured logs, including cold archive"
    elif current_only:
        turns = current_turns()
        log = current_log_path()
        scope = f"the live capture log ({log.name if log else 'none'})"
    else:
        # Default explicit non-archive cross-call: hot window only
        turns = hot_turns()
        scope = "the last two hours of captured conversation (hot window)"

    header_bits = [
        f"# In-call search for: {q}",
        f"# Scope: {scope}",
        "# Each result is a window of turns around the match: what led to",
        "# it and what came after. Answer from this whole slice, not by",
        "# repeating a single matching line.",
    ]
    if not q:
        header_bits.append("# No search query was given.")
        header_bits.append("")
        return "\n".join(header_bits), 0

    slices, hits = search_turns(q, turns)
    if not hits:
        header_bits.append(f"# No matches in {scope}.")
        if not archive:
            header_bits.append(
                "# Older conversation is cold archive; use an explicit lookup to search it."
            )
        header_bits.append("")
        return "\n".join(header_bits), 0

    header_bits.append(
        f"# {len(hits)} match{'es' if len(hits) != 1 else ''} "
        f"in {len(slices)} window{'s' if len(slices) != 1 else ''}, "
        f"across {len(turns)} turns in scope."
    )
    header_bits.append("")
    parts = ["\n".join(header_bits)]
    for n, sl in enumerate(slices, 1):
        hit_lines = []
        for i, score, t in sl["hits"]:
            hit_lines.append(
                f"{t['speaker']} at {format_stamp(t['stamp'])}: {t['text']}"
            )
        srcs = []
        seen = set()
        for t in sl["turns"]:
            if t["logfile"] not in seen:
                seen.add(t["logfile"])
                srcs.append(t["logfile"])
        parts.append(f"# --- window {n} of {len(slices)} ---")
        parts.append(f"# Matches: {'; '.join(hit_lines)}")
        parts.append(f"# Source: {', '.join(srcs)}")
        parts.append(render_turns(sl["turns"], include_source=len(srcs) > 1))
        parts.append("")
    return "\n".join(parts).rstrip() + "\n", len(hits)


def write_search(query, current_only=True, archive=False, path=None):
    path = Path(path) if path else SEARCH_PATH
    text, n = build_search_text(query, current_only=current_only, archive=archive)
    _atomic_write(path, text)
    return path, text, n


def cmd_hot(args):
    path, text = write_hot_window()
    sys.stdout.write(text)
    print(f"# Wrote {path}", file=sys.stderr)
    return 0


def cmd_search(args, archive=False):
    query = " ".join(args.query).strip()
    archive = archive or getattr(args, "archive", False)
    current_only = not archive and not getattr(args, "hot", False)
    if getattr(args, "hot", False) and not archive:
        current_only = False
    path, text, n = write_search(query, current_only=current_only, archive=archive)
    sys.stdout.write(text)
    print(f"# Wrote {path} ({n} matches)", file=sys.stderr)
    return 0 if n or not query else 1


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Hot window and in-call search for captured conversation."
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hot", help="Write and print the last two hours of captured conversation.")
    s = sub.add_parser("search", help="Search the live capture log; return a window around each match.")
    s.add_argument("query", nargs="+", help="Keyword or phrase")
    s.add_argument("--archive", action="store_true", help="Explicit lookup: also search cold archive (older than two hours).")
    s.add_argument("--hot", action="store_true", help="Search only the two-hour hot window, including prior calls in that window.")
    lu = sub.add_parser("lookup", help="Explicit lookup across all logs, including cold archive.")
    lu.add_argument("query", nargs="+", help="Keyword or phrase")
    args = p.parse_args(argv)
    if args.cmd == "hot":
        return cmd_hot(args)
    if args.cmd == "lookup":
        return cmd_search(args, archive=True)
    return cmd_search(args)


if __name__ == "__main__":
    sys.exit(main())
