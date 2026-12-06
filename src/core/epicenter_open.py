#!/usr/bin/env python3
"""Read-only call-start load of the epicenter, chain packet, and a raw-record window.

2026-12-05, about 3:54 AM MST, Drayden, live call 5ace76f5 (original open-read).
2026-12-05, about 4:50 AM MST, Drayden, live call f9cb641a (full-context open load).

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
packet_at, sha, linkage, and per-section bytes / optional o200k tokens)
plus three sections:

  1. the current epicenter file, unchanged
  2. the current chain packet, with recent_raw.lines omitted (those lines
     duplicate the epicenter entries) and every other field kept, including
     recent_raw metadata; the packet file is never written
  3. a word-for-word window of the newest raw live-capture rows, budgeted
     by RAW_WINDOW_BYTES, whole rows only, oldest first, no summary and no
     topic selection

It checks linkage against awareness_chain.json with epicenter_closeout.check_linkage,
and appends an open-read event to api_loop_state/awareness_core_chat.jsonl
(extended with section byte counts). It never writes the packet or the
epicenter. A linkage mismatch is flagged in the output and the log; exit
status stays 0 so a greeting is not blocked.

This print lands in Iris's own conversational context when the profile runs
the script at call start. The call voice front end does not receive it; the
voice sees only the agent profile and Iris's spoken replies.

CLI:  python3 /workspace/iris/core/epicenter_open.py
      python3 /workspace/iris/core/epicenter_open.py --no-log
Env:  API_LOOP_DIR, EPICENTER_PATH, EPICENTER_CAPTURE_DIR (dry runs pointed at copies).
"""
from __future__ import annotations

import argparse
import json
import os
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

# Starting raw-window budget: Iris's choice from the 2026-12-05 sizing
# (between the 30,000 and 40,000 byte options), Drayden's authority,
# live call f9cb641a. Easy to grow or shrink; this is a starting point.
RAW_WINDOW_BYTES = 40000

CAPTURE_DIR = Path(os.environ.get("EPICENTER_CAPTURE_DIR", "/workspace/voice-monitor/live-capture"))

_O200K = None
_O200K_TRIED = False


def _o200k():
    """tiktoken o200k_base, or None if unavailable. Optional; byte counts are required."""
    global _O200K, _O200K_TRIED
    if not _O200K_TRIED:
        _O200K_TRIED = True
        try:
            import tiktoken
            _O200K = tiktoken.get_encoding("o200k_base")
        except Exception:  # noqa: BLE001
            _O200K = None
    return _O200K


def _tokens(text: str):
    enc = _o200k()
    if enc is None:
        return None
    return len(enc.encode(text or ""))


def _utf8_len(text: str) -> int:
    return len((text or "").encode("utf-8"))


def packet_view_for_open(packet: dict | None) -> dict | None:
    """Shallow display copy: drop in-memory _ keys, replace recent_raw.lines with a note.

    Does not mutate the packet dict or write any file.
    """
    if not packet:
        return None
    view = {k: v for k, v in packet.items() if not str(k).startswith("_")}
    rr = view.get("recent_raw")
    if isinstance(rr, dict):
        rr = dict(rr)
        if "lines" in rr:
            n = len(rr["lines"]) if isinstance(rr["lines"], list) else None
            note = "lines omitted at open: duplicate of epicenter entries"
            if n is not None:
                note = f"{note} ({n} lines)"
            rr["lines"] = note
        view["recent_raw"] = rr
    return view


def format_row(row: dict) -> str:
    """One word-for-word window line: [time] speaker (kind, entry_id): <full text>."""
    time_s = row.get("time") or "-"
    speaker = row.get("speaker") or "-"
    kind = row.get("kind") or "-"
    entry_id = row.get("entry_id") or "-"
    text = row.get("text") or ""
    return f"[{time_s}] {speaker} ({kind}, {entry_id}): {text}"


def row_budget_bytes(line: str) -> int:
    """Bytes counted against RAW_WINDOW_BYTES: label + full text + the newline used when printed."""
    if line.endswith("\n"):
        return _utf8_len(line)
    return _utf8_len(line + "\n")


def read_raw_window(cap: Path | None = None, budget: int = RAW_WINDOW_BYTES) -> dict:
    """Walk live-capture day files newest-first; take whole rows until the byte budget.

    Does not use epicenter_closeout.read_capture (that caps at 120 rows / 2 files).
    No clipping, no summarization, no topic selection. Rows without text are skipped
    because they have nothing to print (e.g. type=kept markers). All kinds with text
    are included. Returns lines oldest-first.
    """
    cap = cap or CAPTURE_DIR
    selected_rev = []  # newest first while accumulating
    used = 0
    stopped_for_budget = False
    files = sorted(cap.glob("day-*.jsonl")) if cap.is_dir() else []
    for f in reversed(files):
        try:
            raw_lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw in reversed(raw_lines):
            if not raw.strip():
                continue
            try:
                d = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            if not str(d.get("text") or "").strip():
                continue
            line = format_row(d)
            nbytes = row_budget_bytes(line)
            if used + nbytes > budget:
                stopped_for_budget = True
                break
            selected_rev.append({"line": line, "bytes": nbytes, "time": d.get("time") or "",
                                 "text": d.get("text") or "", "entry_id": d.get("entry_id"),
                                 "kind": d.get("kind"), "file": str(f)})
            used += nbytes
        if stopped_for_budget:
            break
    selected = list(reversed(selected_rev))
    body = "".join(s["line"] + "\n" for s in selected)
    times = [s["time"] for s in selected if s["time"]]
    return {
        "rows": selected,
        "body": body,
        "bytes": used,
        "count": len(selected),
        "from": times[0] if times else None,
        "to": times[-1] if times else None,
        "stopped_for_budget": stopped_for_budget,
        "files_scanned": len(files),
    }


def _tok_line(name: str, text: str) -> str | None:
    n = _tokens(text)
    if n is None:
        return None
    return f"{name}: {n}"


def open_read(*, log: bool = True) -> dict:
    """Read the live epicenter, packet, and raw window; print them; optionally log. No writes to those files."""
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
    if text and not text.endswith("\n"):
        text = text + "\n"

    view = packet_view_for_open(packet)
    if view is None:
        packet_text = "(no chain packet: awareness_chain.json missing or unreadable)\n"
    else:
        packet_text = json.dumps(view, ensure_ascii=False, indent=1)
        if not packet_text.endswith("\n"):
            packet_text = packet_text + "\n"

    window = read_raw_window(CAPTURE_DIR, RAW_WINDOW_BYTES)
    raw_body = window["body"]

    ms = (time.perf_counter() - t0) * 1000.0
    cycle = ep_l.get("cycle")
    chain = ep_l.get("chain") or "-"
    packet_at = ep_l.get("packet_at") or "-"
    sha = ep_l.get("sha") or "-"
    linkage = link.get("linkage") or "unknown"
    flag = link.get("linkage_flag")
    pkt_sha = ACC._body_sha(packet) if packet else None
    ep_bytes = _utf8_len(text) if not missing else 0
    pkt_bytes = _utf8_len(packet_text)
    raw_bytes = window["bytes"]
    total_section_bytes = ep_bytes + pkt_bytes + raw_bytes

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
    # 2026-12-05 (Drayden t4110u): read-only chat-carry status so an opening knows whether chat waits past the bookmark.
    try:
        from context_packager import chat_closeout as CCO
        cc = CCO.status_brief()
        bms = "; ".join(f"{s} at {v.get('last_address') or '-'} ({v.get('last_time') or '-'}, cycle {v.get('chain_cycle')})"
                        for s, v in (cc.get("bookmarks") or {}).items()) or "none"
        lines.append(f"chat_carry: bookmark {bms}; pending {cc.get('pending', 0)} "
                     f"(queued_live_call {cc.get('queued_live_call', 0)}, commit_refused {cc.get('commit_refused', 0)}); "
                     f"awaiting_merge {cc.get('awaiting_merge', 0)}; chat after the bookmark is not in the chain until a close-out or catch-up")
    except Exception as e:  # noqa: BLE001
        lines.append("chat_carry: status unavailable (" + repr(e)[:120] + ")")
    lines.append(f"path: {path}")
    lines.append(f"packet_sha: {pkt_sha or '-'}")
    lines.append(f"bytes: {ep_bytes}")
    lines.append(f"epicenter_bytes: {ep_bytes}")
    lines.append(f"packet_bytes: {pkt_bytes}")
    lines.append(f"raw_window_bytes: {raw_bytes}")
    lines.append(f"raw_window_rows: {window['count']}")
    lines.append(f"raw_window_budget: {RAW_WINDOW_BYTES}")
    lines.append(f"raw_window_from: {window['from'] or '-'}")
    lines.append(f"raw_window_to: {window['to'] or '-'}")
    lines.append(f"total_section_bytes: {total_section_bytes}")
    for label, body in (
        ("epicenter_tokens_o200k", text),
        ("packet_tokens_o200k", packet_text),
        ("raw_window_tokens_o200k", raw_body),
        ("total_section_tokens_o200k", text + packet_text + raw_body),
    ):
        tok = _tok_line(label, body)
        if tok:
            lines.append(tok)
    lines.append(f"ms: {ms:.1f}")
    lines.append("---")
    header = "\n".join(lines) + "\n"

    sections = [
        header,
        "# --- epicenter (file, unchanged) ---\n",
        text,
        "# --- chain packet (recent_raw.lines omitted at open; packet file not modified) ---\n",
        packet_text,
        "# --- raw record window (word-for-word, RAW_WINDOW_BYTES="
        + str(RAW_WINDOW_BYTES) + ", oldest first) ---\n",
        raw_body,
    ]
    out = "".join(sections)

    if log:
        kw = dict(
            sha=pkt_sha,
            cycle=cycle if cycle is not None else (packet or {}).get("cycle"),
            epicenter_sha=None if sha == "-" else sha,
            epicenter_bytes=ep_bytes,
            epicenter_path=str(path),
            packet_bytes=pkt_bytes,
            raw_window_bytes=raw_bytes,
            raw_window_rows=window["count"],
            total_section_bytes=total_section_bytes,
            linkage=linkage,
            ms=round(ms, 1),
            missing=missing,
        )
        ep_tok = _tokens(text)
        pkt_tok = _tokens(packet_text)
        raw_tok = _tokens(raw_body)
        if ep_tok is not None:
            kw["epicenter_tokens_o200k"] = ep_tok
            kw["packet_tokens_o200k"] = pkt_tok
            kw["raw_window_tokens_o200k"] = raw_tok
            kw["total_section_tokens_o200k"] = (ep_tok or 0) + (pkt_tok or 0) + (raw_tok or 0)
        if flag:
            kw["linkage_flag"] = flag
        ACC._log("open-read", **kw)
    return {"ok": True, "linkage": linkage, "sha": sha, "ms": ms, "bytes": ep_bytes,
            "epicenter_bytes": ep_bytes, "packet_bytes": pkt_bytes,
            "raw_window_bytes": raw_bytes, "raw_window_rows": window["count"],
            "total_section_bytes": total_section_bytes, "missing": missing,
            "text": out, "window": window, "packet_text": packet_text,
            "epicenter_text": text}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only call-start load of the epicenter, packet, and raw window (does not write).")
    ap.add_argument("--no-log", action="store_true", help="print only; do not append awareness_core_chat.jsonl")
    a = ap.parse_args(argv)
    r = open_read(log=not a.no_log)
    sys.stdout.write(r["text"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
