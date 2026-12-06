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
    verbatim with no character cap (2026-12-05 uncap, call f9cb641a), Iris's text FULL (epicenter.IRIS_FULL), redacted, 20,000 B cap;
  * adds the exchange being committed (his_words / reply) as tag "commit cN" (chat turns are not in the capture);
  * writes the file with state "closed", src "closeout-rebuild", call "rolling" so nothing treats it as a live call;
  * returns a bounded `recent_raw` section (<= RAW_BYTES) for the carried packet. The packet writer is still only
    api_loop.write_state; this module never touches awareness_chain.json.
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


def build_buffer(P: dict, rows: list[dict], extra: tuple | None = None, now_dt=None, linkage: dict | None = None):
    """Fresh buffer from capture rows (+ optional (his_words, reply, cycle) chat exchange). Not saved."""
    now_dt = now_dt or ep.now()
    b = ep.empty()
    b["call"], b["src"], b["state"] = ROLLING_CALL, "closeout-rebuild", "closed"
    if linkage:
        if linkage.get("cycle") is not None:
            b["cycle"] = linkage["cycle"]
        if "chain" in linkage:
            b["chain"] = linkage["chain"] or "-"
        if linkage.get("packet_at"):
            b["packet_at"] = linkage["packet_at"]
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
    """Newest-last lines, bounded: whole entries from the newest backwards until the byte budget is used.
    Drayden's lines are never head/tail clipped here (2026-12-05 uncap). Iris entries over IRIS_PKT_CHARS
    are still head+tail in the packet only (full text stays in the epicenter file). Over budget, older
    whole lines are dropped."""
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


def packet_stamp(dt=None) -> str:
    """Shared stamp format: 'YYYY-MM-DD HH:MM:SS MST' (same as api_loop written_at)."""
    dt = dt or ep.now()
    return dt.strftime("%Y-%m-%d %H:%M:%S") + " MST"


def _label_from_packet_stamp(stamp: str) -> str:
    try:
        body = (stamp or "").replace(" MST", "").strip()
        dt = datetime.strptime(body, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ep.TZ)
        return ep.label(dt)
    except Exception:  # noqa: BLE001
        return ep.label(ep.now())


def build_for_packet(his_words: str, reply: str, cycle: int, write: bool = True,
                     prev_sha: str | None = None, stamp: str | None = None) -> dict:
    """Rebuild the epicenter (unless write=False) and return the packet's `recent_raw` section.

    Back-pointer design (2026-12-05, call 7e816537): the packet sha covers recent_raw, which
    includes epicenter_sha, so the epicenter cannot store the sha of the packet that contains it.
    The epicenter header records the packet's prev_sha (`chain`, the sha this cycle links from),
    the new cycle, and one shared stamp (`packet_at`). The packet records epicenter_sha and uses
    that same stamp as written_at / recent_raw.built_at. Both are set inside the commit write lock.
    """
    P = ep.paths()
    # 2026-12-05 dry-run guard: a run with API_LOOP_DIR set (a dry run) and no EPICENTER_PATH override would
    # write the LIVE hot/epicenter.md. Never allow that: build and report only, write nothing.
    if write and os.environ.get("API_LOOP_DIR", "").strip() and not os.environ.get("EPICENTER_PATH", "").strip():
        write = False
    rows = read_capture()
    now_dt = ep.now()
    stamp = stamp or packet_stamp(now_dt)
    linkage = {"cycle": cycle, "chain": prev_sha or "-", "packet_at": stamp}
    b = build_buffer(P, rows, (his_words, reply, cycle), now_dt=now_dt, linkage=linkage)
    lines = recent_raw(b)
    info = {"path": str(P["buf"]), "written": False}
    updated = _label_from_packet_stamp(stamp)
    if write:
        with ep.Lock(P["buf"]):
            prev = ep.load(P)
            if prev["src"] != "closeout-rebuild":   # first takeover: old (Nov 29) entries become ledger pointers once
                for e in prev["entries"]:
                    ep.pic.append_line(P["ledger"], ep.ledger_row(prev, e, "replaced-by-rolling"))
            txt = ep.save(b, P, updated=updated)
        info.update(written=True, bytes=len(txt.encode("utf-8")),
                    sha256=hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16])
    else:
        b["updated"] = updated
        txt = ep.render(b)
        info.update(bytes=len(txt.encode("utf-8")), sha256=hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16])
    return {"source": "core/epicenter_closeout.py: live-capture (relay/reply/wrapup) + this commit's exchange",
            "built_at": stamp, "epicenter_file": info["path"], "epicenter_sha": info["sha256"],
            "epicenter_bytes": info["bytes"], "epicenter_entries": len(b["entries"]),
            "note": ("Raw texture, newest last. Drayden's lines are the voice call agent's relay text (not his exact "
                     "words); Iris's lines are full except an Iris entry over %d chars is head+tail here (full text is "
                     "in the epicenter file). Chat turns appear only as the committed exchange (tag commit)." % IRIS_PKT_CHARS),
            "lines": lines}


def read_linkage(path: Path | None = None) -> dict:
    """Read the epicenter's back-pointer fields and current content sha. Missing file is ok."""
    path = Path(path or os.environ.get("EPICENTER_PATH") or ep.paths()["buf"])
    out = {"path": str(path), "exists": path.is_file(), "sha": None, "cycle": None, "chain": None, "packet_at": None}
    if not path.is_file():
        return out
    try:
        txt = path.read_text(encoding="utf-8")
    except OSError:
        return out
    out["sha"] = hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16]
    b = ep.parse_buffer(txt)
    ch = b.get("chain")
    out["cycle"] = b.get("cycle")
    out["chain"] = None if ch in (None, "", "-") else ch
    out["packet_at"] = None if b.get("packet_at") in (None, "", "-") else b.get("packet_at")
    return out


def check_linkage(packet: dict | None) -> dict:
    """Compare the epicenter's stored pointer and cycle with the packet being received.

    Never refuses the receive. A mismatch is a visible flag only. Also flags if the
    current epicenter sha differs from the epicenter_sha the packet recorded.
    Pre-link state (no header pointer and no packet recent_raw sha) is "unlinked", not a mismatch.
    """
    raw = (packet or {}).get("recent_raw") if isinstance(packet, dict) else None
    path = None
    if isinstance(raw, dict) and raw.get("epicenter_file"):
        path = Path(raw["epicenter_file"])
    ep_l = read_linkage(path)
    pkt_cycle = packet.get("cycle") if isinstance(packet, dict) else None
    pkt_chain = packet.get("chain") if isinstance(packet, dict) else None
    if pkt_chain in ("", "-"):
        pkt_chain = None
    pkt_sha_rec = raw.get("epicenter_sha") if isinstance(raw, dict) else None
    pkt_at = packet.get("written_at") if isinstance(packet, dict) else None
    has_ep = ep_l["cycle"] is not None or bool(ep_l["chain"]) or bool(ep_l["packet_at"])
    has_pkt = bool(pkt_sha_rec)
    if not packet or (not has_ep and not has_pkt):
        return {"linkage": "unlinked", "linkage_flag": None, "epicenter": ep_l}

    mismatches = []
    if ep_l["cycle"] is not None and pkt_cycle is not None:
        try:
            if int(ep_l["cycle"]) != int(pkt_cycle):
                mismatches.append(f"cycle epicenter={ep_l['cycle']} packet={pkt_cycle}")
        except (TypeError, ValueError):
            if str(ep_l["cycle"]) != str(pkt_cycle):
                mismatches.append(f"cycle epicenter={ep_l['cycle']} packet={pkt_cycle}")
    elif has_ep and ep_l["cycle"] is None and pkt_cycle is not None:
        mismatches.append(f"cycle missing on epicenter, packet={pkt_cycle}")
    elif has_pkt and ep_l["cycle"] is not None and pkt_cycle is None:
        mismatches.append(f"cycle epicenter={ep_l['cycle']} missing on packet")
    elif has_pkt and ep_l["cycle"] is None and pkt_cycle is not None:
        mismatches.append(f"cycle missing on epicenter, packet={pkt_cycle}")

    if ep_l["chain"] and pkt_chain and ep_l["chain"] != pkt_chain:
        mismatches.append(f"chain epicenter={ep_l['chain']} packet={pkt_chain}")
    elif has_ep and not ep_l["chain"] and pkt_chain:
        mismatches.append(f"chain missing on epicenter, packet={pkt_chain}")
    elif has_pkt and ep_l["chain"] and not pkt_chain:
        mismatches.append(f"chain epicenter={ep_l['chain']} missing on packet")

    if pkt_sha_rec:
        if not ep_l["sha"]:
            mismatches.append(f"epicenter file missing; packet recorded sha={pkt_sha_rec}")
        elif ep_l["sha"] != pkt_sha_rec:
            mismatches.append(f"epicenter sha now={ep_l['sha']} packet recorded={pkt_sha_rec}")

    if ep_l["packet_at"] and pkt_at and ep_l["packet_at"] != pkt_at:
        mismatches.append(f"stamp epicenter={ep_l['packet_at']} packet written_at={pkt_at}")

    if mismatches:
        return {"linkage": "mismatch", "linkage_flag": "linkage mismatch: " + "; ".join(mismatches),
                "epicenter": ep_l}
    return {"linkage": "ok", "linkage_flag": None, "epicenter": ep_l}


if __name__ == "__main__":
    r = build_for_packet("", "", 0, write=False)
    print(json.dumps(r, ensure_ascii=False, indent=1))
