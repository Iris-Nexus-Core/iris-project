#!/usr/bin/env python3
"""Write stamps for summary files (Drayden, call 8d6121ae, 2026-11-24 11:06 PM MST: fix stale summaries).

Every writer of a file the thinking box's triage reads stamps the real current time, America/Phoenix,
at write time. Never backdated; old content is never given a stamp it did not have.

  Last written: 2026-11-24 23:15:02 MST (whole file; by core/hot_tables.py build)
      the file was written; "whole file" = every section was rewritten now,
      "partial: ..." = only part was rewritten (sections without their own stamp may be older)
  Section last written: 2026-11-24 23:15:02 MST
      this section (up to the next header) was written now
  Last written: 2026-11-24 23:15:02 MST (block appended by ...)
      one append-only block (SUMMARIES.md); the stamp belongs to that block only

A line may carry a comment prefix ("# ", "- "). Readers: STAMP_RE / parse().
"""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Phoenix")
FMT = "%Y-%m-%d %H:%M:%S"
STAMP_RE = re.compile(r"^[#>\-\s]*(Section last written|Last written): (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) MST\b(.*)$")
FILE_STAMP_RE = re.compile(r"^[#>\-\s]*Last written: \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} MST\b.*$")
SECTION_STAMP_RE = re.compile(r"^[#>\-\s]*Section last written: \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} MST\b.*$")


def now_mst(now=None):
    """'YYYY-MM-DD HH:MM:SS MST' for now (or a given aware/naive-UTC-less datetime / epoch seconds)."""
    if now is None:
        d = datetime.now(TZ)
    elif isinstance(now, (int, float)):
        d = datetime.fromtimestamp(now, TZ)
    else:
        d = now.astimezone(TZ)
    return d.strftime(FMT) + " MST"


def file_stamp(writer, scope="whole file", prefix="", now=None):
    return f"{prefix}Last written: {now_mst(now)} ({scope}; by {writer})"


def section_stamp(prefix="", now=None):
    return f"{prefix}Section last written: {now_mst(now)}"


def block_stamp(writer, prefix="", now=None):
    return f"{prefix}Last written: {now_mst(now)} (block appended by {writer})"


def set_file_stamp(text, writer, scope="whole file", prefix="", now=None, after_line=1, search_lines=8):
    """Replace the file-level stamp in the first search_lines lines, or insert one after line `after_line`."""
    lines = text.split("\n")
    line = file_stamp(writer, scope, prefix, now)
    for i, l in enumerate(lines[:search_lines]):
        if FILE_STAMP_RE.match(l):
            lines[i] = line
            return "\n".join(lines)
    k = min(after_line, len(lines))
    return "\n".join(lines[:k] + [line] + lines[k:])


def stamp_sections(text, header_prefix="### ", prefix="", now=None):
    """Put (or refresh) a 'Section last written' line right under every header starting with header_prefix."""
    lines = text.split("\n")
    out, i, line = [], 0, section_stamp(prefix, now)
    while i < len(lines):
        out.append(lines[i])
        if lines[i].startswith(header_prefix):
            if i + 1 < len(lines) and SECTION_STAMP_RE.match(lines[i + 1]):
                i += 1  # drop the old one
            out.append(line)
        i += 1
    return "\n".join(out)


def stamp_one_section(text, title, header_prefix="### ", prefix="", now=None):
    """Refresh the section stamp of the one section '<header_prefix><title>'."""
    lines = text.split("\n")
    for i, l in enumerate(lines):
        if l.startswith(header_prefix) and l[len(header_prefix):].strip() == title:
            if i + 1 < len(lines) and SECTION_STAMP_RE.match(lines[i + 1]):
                lines[i + 1] = section_stamp(prefix, now)
            else:
                lines.insert(i + 1, section_stamp(prefix, now))
            break
    return "\n".join(lines)


def parse(line):
    """(kind, epoch_seconds, rest) for a stamp line, else None. kind: 'section' | 'file' | 'block'."""
    m = STAMP_RE.match(line or "")
    if not m:
        return None
    t = datetime.strptime(m.group(2), FMT).replace(tzinfo=TZ).timestamp()
    rest = m.group(3)
    if m.group(1).startswith("Section"):
        return ("section", t, rest)
    if "block appended" in rest:
        return ("block", t, rest)
    return ("file", t, rest)
