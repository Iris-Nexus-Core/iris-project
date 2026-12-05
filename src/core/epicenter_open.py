#!/usr/bin/env python3
"""Read-only call-start load of the epicenter for Grok Bot app calls.

2026-12-05, about 3:54 AM MST, Drayden, live call 5ace76f5.

Why this exists
---------------
A Grok Bot app call has no automatic step that reads hot/epicenter.md into
context before the first spoken line. The PC voice_loop path loads the
epicenter through context_packager/live_context.py; that loop is not running
on an app call. awareness_core_app_voice.open_call receives the packet at
first inbound, but only if a turn actually runs it, and it does not print
the epicenter. The 2026-12-05 close-out rebuild and two-way link write the
file; they do not load it at call start.

Do not use core/epicenter.py open: that command starts a live buffer and can
ledger-point the closeout-rebuild entries, then rewrite the file. Do not rely
on core/epicenter.py read: freshness() treats state "closed" as stale and
skips the print (the close-out rebuild is written closed / src closeout-rebuild
/ call rolling on purpose).

This script only reads. It prints a short facts header (cycle, chain,
packet_at, sha, linkage) plus the current epicenter file (already the
newest 20 entries / 20,000 B cap), checks linkage against carried_state.json
with epicenter_closeout.check_linkage, and appends an open-read event to
api_loop_state/awareness_core_chat.jsonl. It never writes the packet or the
epicenter. A linkage mismatch is flagged in the output and the log; exit
status stays 0 so a greeting is not blocked.

CLI:  python3 /workspace/iris/core/epicenter_open.py
      python3 /workspace/iris/core/epicenter_open.py --no-log
Env:  API_LOOP_DIR, EPICENTER_PATH (dry runs pointed at copies).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VO = HERE.parent / "jobs" / "voice-ownership"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(VO) not in sys.path:
    sys.path.insert(0, str(VO))

from context_packager import api_loop as AL  # noqa: E402
from context_packager import awareness_core_chat as ACC  # noqa: E402
import epicenter_closeout as EC  # noqa: E402


def open_read(*, log: bool = True) -> dict:
    """Read the live epicenter and packet, print them, optionally log. No writes to either file."""
    t0 = time.perf_counter()
    packet = AL.read_state()
    try:
        link = EC.check_linkage(packet)
    except Exception as e:  # noqa: BLE001
        link = {"linkage": "check_failed", "linkage_flag": "linkage check failed: " + repr(e)[:160],
                "epicenter": {}}
    ep_l = link.get("epicenter") or {}
    path = Path(ep_l.get("path") or (packet or {}).get("recent_raw", {}).get("epicenter_file")
                or "/workspace/iris/ai-memory/hot/epicenter.md")
    text = ""
    missing = False
    if path.is_file():
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            missing = True
            text = f"(epicenter unreadable: {e!r})\n"
    else:
        missing = True
        text = f"(epicenter file missing: {path})\n"
    ms = (time.perf_counter() - t0) * 1000.0
    cycle = ep_l.get("cycle")
    chain = ep_l.get("chain") or "-"
    packet_at = ep_l.get("packet_at") or "-"
    sha = ep_l.get("sha") or "-"
    linkage = link.get("linkage") or "unknown"
    flag = link.get("linkage_flag")
    pkt_sha = ACC._body_sha(packet) if packet else None
    nbytes = len(text.encode("utf-8")) if not missing else 0

    lines = [
        "# epicenter open-read (read-only; not epicenter.py open)",
        f"cycle: {cycle if cycle is not None else '-'}",
        f"chain: {chain}",
        f"packet_at: {packet_at}",
        f"sha: {sha}",
        f"linkage: {linkage}",
    ]
    if flag:
        lines.append(f"linkage_flag: {flag}")
    if missing:
        lines.append(f"missing: {path}")
    lines.append(f"path: {path}")
    lines.append(f"packet_sha: {pkt_sha or '-'}")
    lines.append(f"bytes: {nbytes}")
    lines.append(f"ms: {ms:.1f}")
    lines.append("---")
    out = "\n".join(lines) + "\n"
    if text and not text.endswith("\n"):
        text = text + "\n"
    out = out + text

    if log:
        kw = dict(
            sha=pkt_sha,
            cycle=cycle if cycle is not None else (packet or {}).get("cycle"),
            epicenter_sha=None if sha == "-" else sha,
            epicenter_bytes=nbytes,
            epicenter_path=str(path),
            linkage=linkage,
            ms=round(ms, 1),
            missing=missing,
        )
        if flag:
            kw["linkage_flag"] = flag
        ACC._log("open-read", **kw)
    return {"ok": True, "linkage": linkage, "sha": sha, "ms": ms, "bytes": nbytes,
            "missing": missing, "text": out}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only call-start load of the epicenter (does not write).")
    ap.add_argument("--no-log", action="store_true", help="print only; do not append awareness_core_chat.jsonl")
    a = ap.parse_args(argv)
    r = open_read(log=not a.no_log)
    sys.stdout.write(r["text"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
