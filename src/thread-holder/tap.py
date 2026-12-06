#!/usr/bin/env python3
"""Relay tap CLI for the thread holder's live intake (Dec 5, 2026).

What it is, plainly: the demon's REAL live source is the voice monitor's capture file (passive, no action needed;
see intake.py). This CLI is the optional second path: Iris calls it herself on a relayed turn to drop the line into a
spool the demon tails, tagged with the call id the capture lacks. It is not a stream from the app; there is none on
the box. A line that reaches both paths lands once (the second becomes an alias).

  python3 tap.py add --call <id> --speaker drayden_via_call_agent|iris [--text-file - | --text "..."]
  python3 tap.py status        # source health, cursor, last landed live lines
Writes only state/tap_spool.jsonl (append + fsync under flock). Returns in well under a second. No network, no API.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402

SPEAKERS = ("drayden_via_call_agent", "iris")


def add(call: str, speaker: str, text: str) -> dict:
    text = text.strip()
    if speaker == "drayden_via_call_agent":
        text = re.sub(r"^\s*the call:\s*", "", text, flags=re.I)     # the relay's own prefix, not part of the line
    if not text:
        return {"ok": False, "error": "empty text"}
    if len(text) > 20000 or "\x00" in text:
        return {"ok": False, "error": "text too long or contains NUL"}
    call = re.sub(r"^voice:", "", call or "").strip() or None
    row = {"type": "tap", "tap_id": uuid.uuid4().hex, "call_id": call, "speaker": speaker,
           "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S MST"), "t_ms": int(time.time() * 1000), "text": text}
    with open(C.TAP_SPOOL, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
        fcntl.flock(f, fcntl.LOCK_UN)
    return {"ok": True, "key": f"tap:{row['tap_id'][:16]}", "spool": str(C.TAP_SPOOL),
            "note": "lands within ~1-3 s while the demon runs"}


def status() -> dict:
    st = C.load_state()
    hb = C.read_heartbeat() or {}
    caps = sorted(C.CAPTURE.glob("day-*.jsonl"))
    last = caps[-1] if caps else None
    return {"demon_heartbeat": hb.get("at_s"), "intake": st.get("intake"),
            "capture_file": str(last) if last else None,
            "capture_mtime": datetime.fromtimestamp(last.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S MST") if last else None,
            "tap_spool_bytes": C.TAP_SPOOL.stat().st_size if C.TAP_SPOOL.exists() else 0,
            "warm_lines": st.get("counts", {}).get("lines"), "landed_live": st.get("counts", {}).get("landed_live")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--call", default=None)
    a.add_argument("--speaker", required=True, choices=SPEAKERS)
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--text-file")
    g.add_argument("--text")
    sub.add_parser("status")
    ns = ap.parse_args(argv)
    if ns.cmd == "add":
        text = ns.text if ns.text is not None else (sys.stdin.read() if ns.text_file == "-" else
                                                    Path(ns.text_file).read_text(encoding="utf-8"))
        r = add(ns.call, ns.speaker, text)
        print(json.dumps(r))
        return 0 if r["ok"] else 1
    print(json.dumps(status(), indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
