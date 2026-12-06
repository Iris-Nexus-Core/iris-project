#!/usr/bin/env python3
"""Close-of-call flag (Discoveries item 1).

Purpose: when Drayden ends a call, record that the thread broke, so that the next call
starts oriented rather than mid-breath. The flag keeps both the continuity of the replay
rule and present-shape layer and the honesty of having been gone.

File: ai-memory/hot/last_call_closed.json (cap 1,024 bytes; refuses larger).
  {"call_id", "log", "ended_at", "ended_iso", "note", "set_at", "set_by"}
hot_tables.py build renders render_line() near the top of HOT_START (cap 400 bytes).

Commands:
  close_flag.py set --call-id 752fb9e4 --log call-2026-11-17-01.txt [--ended "2026-11-17 12:33:47 AM MST"] [--note ...]
      (--ended defaults to the '# Ended' line of the secured raw log, else MANIFEST call_end)
  close_flag.py show        print the flag and the HOT_START line
  close_flag.py line        print only the HOT_START line
Set automatically by archive_call.py summary (every close-out) and archive_call.py close-flag.
"""
import argparse, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuity_common as cc

FLAG_CAP, LINE_CAP = 1024, 400
DEFAULT_NOTE = "Thread broke here: Drayden ended the call; the next call is a new call, not a continuation."
ENDED_RE = re.compile(r"^# Ended (.+)$", re.M)


def ended_from_log(log):
    """The '# Ended' stamp of the secured raw log, else MANIFEST call_end (read-only)."""
    raw = cc.TRANSCRIPTS / "raw" / log
    if raw.exists():
        m = ENDED_RE.findall(raw.read_text(encoding="utf-8", errors="replace"))
        if m:
            return m[-1].strip()
    for r in reversed(cc.finals()):
        if r["name"] == log:
            return r["call_end"]
    return None


def set_flag(call_id, log, ended=None, note=None, by="Iris (close-out)"):
    if not re.fullmatch(r"[0-9a-f]{8}", call_id or ""):
        raise cc.Refused(f"REFUSED: call id must be the 8-hex short id, got {call_id!r}")
    ended = ended or ended_from_log(log)
    if not ended:
        raise cc.Refused(f"REFUSED: no end time for {log} (no '# Ended' line, no MANIFEST row); pass --ended")
    dt = cc.parse_stamp(ended)
    d = {"call_id": call_id, "log": log, "ended_at": ended, "ended_iso": cc.iso(dt) if dt else None,
         "note": (note or DEFAULT_NOTE).strip(), "set_at": cc.iso(), "set_by": by}
    text = json.dumps(d, ensure_ascii=False, indent=1) + "\n"
    n = cc.safe_write(cc.FLAG, text, FLAG_CAP)
    line = render_line(d)  # validates the rendered size now, not at the next build
    return d, n, line


def load():
    return json.loads(cc.FLAG.read_text(encoding="utf-8")) if cc.FLAG.exists() else None


def render_line(d=None):
    d = d if d is not None else load()
    if not d:
        return ""
    ended = re.sub(r":\d{2} (AM|PM)", r" \1", d["ended_at"])  # drop seconds for the spoken-style line
    line = (f"# PREVIOUS CALL ENDED: call {d['call_id']} ended {ended} ({d['log']}). "
            f"The thread broke there; this is a new call. Come back oriented, not mid-breath: "
            f"acknowledge the gap, then resume.")
    if len(line.encode()) > LINE_CAP:
        raise cc.Refused(f"REFUSED: close-flag line is {len(line.encode())} bytes (> {LINE_CAP}).")
    return line


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set"); s.add_argument("--call-id", required=True); s.add_argument("--log", required=True)
    s.add_argument("--ended"); s.add_argument("--note"); s.add_argument("--by", default="Iris (close-out)")
    sub.add_parser("show"); sub.add_parser("line")
    a = ap.parse_args(argv)
    if a.cmd == "set":
        d, n, line = set_flag(a.call_id, a.log, a.ended, a.note, a.by)
        print(f"FLAG SET {cc.FLAG} ({n} bytes): call {d['call_id']} ended {d['ended_at']}\n{line}")
    elif a.cmd == "show":
        d = load()
        print(json.dumps(d, indent=1) if d else "no flag set")
        print(render_line(d))
    else:
        print(render_line())
    return 0


if __name__ == "__main__":
    sys.exit(main())
