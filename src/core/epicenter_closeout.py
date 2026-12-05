#!/usr/bin/env python3
"""Epicenter close-out rebuild + packet section (2026-12-05, Drayden, call 7e816537).

Why this exists: the epicenter file was fed only by jobs/epicenter-daemon (tails the voice monitor's live capture).
That daemon was stopped on 2026-11-29 12:58 AM MST (Drayden's stop-all; DAEMON_STOP + keepalive hold) and is not
to be restarted or replaced by a new scheduled run. So the file is now rebuilt on demand, from the same capture
(read-only) plus the chat exchange being committed, by the existing close-out trigger:
awareness_core_chat.commit() -> build_for_packet(). No daemon, timer, or routine.

What it does (stdlib + core/epicenter.py, no model, no network):
  * reads the newest relay / reply / wrapup items from /workspace/voice-monitor/live-capture/day-*.jsonl (read-only);
  * rebuilds hot/epicenter.md from scratch (idempotent, no cursor): last 10 exchanges (20 entries), Drayden's text
    under epicenter.py's 500-char rule, Iris's text FULL (epicenter.IRIS_FULL), redacted, 16,000 B cap;
  * adds the exchange being committed (his_words / reply) as tag "commit cN" (chat turns are not in the capture);
  * writes the file with state "closed", src "closeout-rebuild", call "rolling" so nothing treats it as a live call;
  * returns a bounded `recent_raw` section (<= RAW_BYTES) for the carried packet. The packet writer is still only
    api_loop.write_state; this module never touches carried_state.json.
Env overrides (dry runs): EPICENTER_PATH, EPICENTER_LEDGER, EPICENTER_CAPTURE_DIR.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import epicenter as ep  # noqa: E402

CAPTURE = Path(os.environ.get("EPICENTER_CAPTURE_DIR", "/workspace/voice-monitor/live-capture"))
ROLLING_CALL = "rolling"
MAX_ROWS = 120          # newest capture rows considered (10 exchanges need far fewer)
RAW_BYTES = 6000        # bound for the packet's recent_raw lines
IRIS_PKT_CHARS = 1500   # per-Iris-entry clip inside the packet only (the epicenter file keeps her full text)
KINDS = ("relay", "reply", "wrapup")


def _dt(s: str):
    try:
        return datetime.strptime((s or "")[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=ep.TZ)
    except Exception:  # noqa: BLE001
        return None


def read_capture(cap: Path = None, max_rows: int = MAX_ROWS) -> list[dict]:
    cap = cap or CAPTURE
    files = sorted(cap.glob("day-*.jsonl"))[-2:]
    rows = []
    for f in files:
        try:
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    d = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if d.get("type") == "item" and d.get("kind") in KINDS and (d.get("text") or "").strip() and _dt(d.get("time")):
                    rows.append(d)
        except OSError:
            continue
    rows.sort(key=lambda d: (d["time"], int(str(d.get("seq") or 0)) if str(d.get("seq") or "0").isdigit() else 0))
    return rows[-max_rows:]


def build_buffer(P: dict, rows: list[dict], extra: tuple | None = None, now_dt=None):
    """Fresh buffer from capture rows (+ optional (his_words, reply, cycle) chat exchange). Not saved."""
    now_dt = now_dt or ep.now()
    b = ep.empty()
    b["call"], b["src"], b["state"] = ROLLING_CALL, "closeout-rebuild", "closed"
    threads: dict[str, str] = {}
    for row in rows:
        dt = _dt(row["time"])
        stamp = ep.label(dt)
        text = row["text"]
        th = row.get("thread") or str(row.get("entry_id", ""))[:5]
        md = dt.strftime("%m-%d")
        eid = row.get("entry_id") or th
        anchor = f"live-capture#{eid} h={ep.h6(text)}"
        ep.commit_pending(b, "spoken")
        if row["kind"] in ("relay", "wrapup"):
            tag = f"{row['kind']} {th} {md}"
            e = ep.add_incoming(b, text, P, speaker="Drayden", stamp=stamp, anchor=anchor, ptrs=None, tag=tag)
            if e is not None:
                e["ptrs"] = ep.auto_ptrs(text, P["cmap"])
        else:
            last = b["entries"][-1] if b["entries"] else None
            tag = f"reply {th} {md}"
            if last and last["speaker"] == "Iris" and last["tag"] == tag and th in threads:
                full = (threads[th] + " " + text).strip()
                last["text"] = ep.trim(ep.redact(full), "Iris")
                last["anchor"] = re.sub(r"h=[0-9a-f]{6}", f"h={ep.h6(full)}", last["anchor"])
                threads[th] = full
            else:
                e = ep.add_iris(b, text, P, stamp=stamp, state="spoken", anchor=anchor, ptrs=[])
                e["tag"] = tag
                e["ptrs"] = ep.auto_ptrs(text, P["cmap"])
                threads[th] = text
    if extra:
        his, reply, cycle = extra
        stamp = ep.label(now_dt)
        md = now_dt.strftime("%m-%d")
        if (his or "").strip():
            e = ep.add_incoming(b, his, P, speaker="Drayden", stamp=stamp,
                                anchor=f"commit-c{cycle} h={ep.h6(his)}", ptrs=None, tag=f"commit c{cycle} {md}")
            if e is not None:
                e["ptrs"] = ep.auto_ptrs(his, P["cmap"])
        if (reply or "").strip():
            e = ep.add_iris(b, reply, P, stamp=stamp, state="spoken", anchor=f"commit-c{cycle}s h={ep.h6(reply)}", ptrs=[])
            e["tag"] = f"commit c{cycle} {md}"
    b["entries"] = b["entries"][-ep.MAX_ENTRIES:]
    for e in b["entries"]:
        e.pop("_full", None)
    ep.evict_and_cap(b, P)
    b["focus"] = None
    return b


def recent_raw(b: dict, max_bytes: int = RAW_BYTES) -> list[str]:
    """Newest-last lines, bounded: whole entries from the newest backwards until the byte budget is used."""
    out, used = [], 0
    for e in reversed(b["entries"]):
        if e["speaker"] == "Other" or e["text"] in ("", ep.SEE):
            continue
        t = e["text"]
        if e["speaker"] == "Iris" and len(t) > IRIS_PKT_CHARS:
            t = t[:IRIS_PKT_CHARS - 200].rstrip() + ep.CUT + t[-180:].lstrip()
        st = ep.parse_stamp(e["stamp"])
        line = f"{st.strftime('%m-%d') + ' ' + ep.tlabel(st) if st else '?'} {e['speaker']} [{e['tag']}]: {t}"
        n = len(line.encode("utf-8")) + 1
        if out and used + n > max_bytes:
            break
        out.append(line)
        used += n
    out.reverse()
    return out


def build_for_packet(his_words: str, reply: str, cycle: int, write: bool = True) -> dict:
    """Rebuild the epicenter (unless write=False) and return the packet's `recent_raw` section."""
    P = ep.paths()
    rows = read_capture()
    b = build_buffer(P, rows, (his_words, reply, cycle))
    lines = recent_raw(b)
    info = {"path": str(P["buf"]), "written": False}
    if write:
        with ep.Lock(P["buf"]):
            prev = ep.load(P)
            if prev["src"] != "closeout-rebuild":   # first takeover: old (Nov 29) entries become ledger pointers once
                for e in prev["entries"]:
                    ep.pic.append_line(P["ledger"], ep.ledger_row(prev, e, "replaced-by-rolling"))
            txt = ep.save(b, P)
        info.update(written=True, bytes=len(txt.encode("utf-8")),
                    sha256=hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16])
    else:
        txt = ep.render(b)
        info.update(bytes=len(txt.encode("utf-8")), sha256=hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16])
    return {"source": "core/epicenter_closeout.py: live-capture (relay/reply/wrapup) + this commit's exchange",
            "built_at": ep.label(ep.now()), "epicenter_file": info["path"], "epicenter_sha": info["sha256"],
            "epicenter_bytes": info["bytes"], "epicenter_entries": len(b["entries"]),
            "note": ("Raw texture, newest last. Drayden's lines are the voice call agent's relay text (not his exact "
                     "words); Iris's lines are full except an Iris entry over %d chars is head+tail here (full text is "
                     "in the epicenter file). Chat turns appear only as the committed exchange (tag commit)." % IRIS_PKT_CHARS),
            "lines": lines}


if __name__ == "__main__":
    r = build_for_packet("", "", 0, write=False)
    print(json.dumps(r, ensure_ascii=False, indent=1))
