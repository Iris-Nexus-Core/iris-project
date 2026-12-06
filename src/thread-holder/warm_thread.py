"""Warm thread builder. Every line verbatim, both sides equally (t4109u), each with time, surface, weight on landing.

Sources (all read-only):
  call : /workspace/voice-monitor/live-capture/day-*.jsonl  (the same raw capture epicenter_open.read_raw_window and
         epicenter_closeout.read_capture use). kinds relay / wrapup (the call agent's account of Drayden's words; not
         his literal words), reply (Iris), end (voice service notice).
  chat : /workspace/iris/ai-memory/chat_archive/stretches/*.jsonl (both sides verbatim, as carried into the chain),
         plus chat after the bookmark is NOT imported (catch-up is Iris's job, never the demon's).
  packet: the current chain packet's his_last / my_last / chat_carry.final_exchange / recent_raw.lines, kept verbatim in
         the meta as the chain's own view (never as a paraphrase in place of the source).
  epicenter: ai-memory/hot/epicenter.md, verbatim, with its sha.
Weight on landing = core/importance.py score() (the running word rules), recomputed in source order so 'repeat' only
sees what came before that line. Iris lines get level None by that rule's design; they are still kept in full.
Retrospective weight (Dec 5, 2026, Drayden's ask on call ec4fc0f5): warm/retro_weights.json is an overlay keyed by line key
+ text_sha. Every rebuild merges it into weight["retro"] (score, reasons, seeded_at, by), so a rebuild never wipes the seeds.
The landing fields (level/kinds/weight/label/rules) are untouched; a sha mismatch means the line changed, so it is not applied.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path

import common as C

CAPTURE_DAYS = 7          # lean rich: a week of call capture
HISTORY = 40              # repeat-detection history window (Drayden-side lines)


def _importance():
    sp = importlib.util.spec_from_file_location("iris_importance_th", str(C.IRIS / "core" / "importance.py"))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


IMP = _importance()


def _role_call(d: dict) -> tuple[str, str]:
    k = d.get("kind")
    if k in ("relay", "wrapup"):
        return "drayden_via_call_agent", "Drayden"      # scored as his turn; text is the call agent's account
    if k == "reply":
        return "iris", "Iris"
    return "voice_service", "Iris"                       # notices are not scored


def _iso_from_capture(t: str) -> str:
    try:
        return datetime.strptime(t.replace(" MST", ""), "%Y-%m-%d %H:%M:%S").isoformat() + "-07:00"
    except Exception:
        return t


def capture_row(d: dict, f: Path, i: int) -> dict | None:
    """One live-capture item -> warm-thread row (unscored). Shared by the rebuild and the live intake."""
    if d.get("type") != "item" or not str(d.get("text") or "").strip():
        return None
    role, scored_as = _role_call(d)
    return {"key": f"call:{d.get('entry_id') or f.name + '#' + str(i)}", "time": _iso_from_capture(d.get("time") or ""),
            "time_src": d.get("time"), "surface": "call", "role": role, "speaker_raw": d.get("speaker"),
            "kind": d.get("kind"), "text": d["text"], "_scored_as": scored_as,
            "source": {"file": str(f), "line": i + 1, "entry_id": d.get("entry_id"), "seq": d.get("seq"),
                       "thread": d.get("thread"), "call_id": d.get("call_id")}}


def call_rows(days: int = CAPTURE_DAYS) -> list[dict]:
    cut = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    out = []
    for f in sorted(C.CAPTURE.glob("day-*.jsonl")):
        if f.stem.replace("day-", "") < cut:
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines()):
            try:
                d = json.loads(line)
            except Exception:
                continue
            r = capture_row(d, f, i)
            if r:
                out.append(r)
    return out


def chat_rows() -> list[dict]:
    out = []
    sd = C.CHAT_ARCHIVE / "stretches"
    for f in sorted(sd.glob("*.jsonl")):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines()):
            try:
                d = json.loads(line)
            except Exception:
                continue
            sp = (d.get("speaker") or "").lower()
            out.append({"key": f"chat:{d.get('key') or d.get('address')}", "time": d.get("time"), "time_src": d.get("time"),
                        "surface": "chat", "role": "drayden" if sp == "drayden" else ("iris" if sp == "iris" else sp),
                        "speaker_raw": d.get("speaker"), "kind": "message", "text": d.get("text") or "",
                        "_scored_as": "Drayden" if sp == "drayden" else "Iris",
                        "source": {"file": str(f), "line": i + 1, "address": d.get("address"), "stretch": f.stem}})
    return out


def load_retro(path: Path | None = None) -> dict:
    d = C.read_json(path or C.RETRO_WEIGHTS, {}) or {}
    return d if isinstance(d.get("entries"), dict) else {"entries": {}}


def apply_retro(lines: list[dict], overlay: dict) -> dict:
    """Merge the retrospective overlay into weight['retro']. Never touches text or landing weight fields."""
    ents = overlay.get("entries") or {}
    seeded = mismatched = 0
    for r in lines:
        e = ents.get(r["key"])
        if not e:
            continue
        if e.get("text_sha") != r["text_sha"]:
            mismatched += 1
            continue
        r["weight"]["retro"] = {"score": e.get("score"), "reasons": e.get("reasons") or [],
                                "seeded_at": e.get("seeded_at") or overlay.get("seeded_at"),
                                "by": e.get("by") or overlay.get("by")}
        seeded += 1
    keys = {r["key"] for r in lines}
    return {"overlay_entries": len(ents), "applied": seeded, "sha_mismatch": mismatched,
            "overlay_keys_absent": sum(1 for k in ents if k not in keys),
            "lines_without_retro": len(lines) - seeded}


def _sort_key(r):
    t = r.get("time") or ""
    try:
        return (datetime.fromisoformat(t).timestamp(), r["key"])
    except Exception:
        return (0, r["key"])


def segments(lines: list[dict]) -> list[dict]:
    """The shape of each appearance: call stretches split at end-of-call notices; chat stretches by archive file."""
    segs, cur = [], None
    for ln in lines:
        sid = ln["source"].get("stretch") if ln["surface"] == "chat" else None
        tag = ("chat", sid) if ln["surface"] == "chat" else ("call", None)
        if (cur is None and ln.get("kind") == "turn" and segs and segs[-1]["_tag"] == tag and segs[-1]["ended_by"]
                and _epoch_safe(ln["time"]) - _epoch_safe(segs[-1]["ended_by"]["time"]) <= 120):
            segs[-1]["lines"] += 1           # a literal turn timed just after the end notice belongs to that call
            segs[-1]["peak_weight"] = max(segs[-1]["peak_weight"], ln["weight"]["weight"])
            continue
        if cur is None or cur["_tag"] != tag:
            cur = {"_tag": tag, "surface": ln["surface"], "stretch": sid, "from": ln["time"], "to": ln["time"],
                   "first_n": ln["n"], "last_n": ln["n"], "lines": 0, "peak_weight": 0, "ended_by": None}
            segs.append(cur)
        cur["to"], cur["last_n"] = ln["time"], ln["n"]
        cur["lines"] += 1
        cur["peak_weight"] = max(cur["peak_weight"], ln["weight"]["weight"])
        if ln["kind"] == "end":
            cur["ended_by"] = {"n": ln["n"], "time": ln["time"], "entry_id": ln["source"].get("entry_id")}
            cur = None
    for s in segs:
        s.pop("_tag", None)
    return segs


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def rebuild_lines() -> tuple[list[dict], int]:
    """Independent full rebuild from the sources (time order, scored in that order, retro merged). Writes nothing."""
    rows = call_rows() + chat_rows()
    seen, lines = set(), []
    for r in sorted(rows, key=_sort_key):
        if r["key"] in seen:            # same source row only; same words at another time are a separate moment
            continue
        seen.add(r["key"])
        lines.append(r)
    hist: list[str] = []
    for n, r in enumerate(lines, 1):
        r["n"] = n
        s = IMP.score(r["text"], r.pop("_scored_as"), hist[-HISTORY:])
        r["weight"] = {"level": s["level"], "kinds": s["kinds"], "weight": s["weight"], "label": s["label"],
                       "rules": "core/importance.py score() at landing"}
        if r["role"] in ("drayden", "drayden_via_call_agent"):
            hist.append(r["text"])
        r["text_sha"] = text_sha(r["text"])
    apply_retro(lines, load_retro())
    return lines, len(rows)


def read_live(path: Path | None = None) -> list[dict]:
    """The live warm thread in append order. A torn last line (crash mid-append) is skipped."""
    p = path or C.WARM
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def with_overlays(lines: list[dict]) -> tuple[list[dict], dict]:
    """Read-time view: copies of the lines with the CURRENT retro overlay merged (the live file is append-only, so
    seeds Iris adds later are merged here, never written back into landed lines)."""
    cp = [json.loads(json.dumps(r)) for r in lines]
    for r in cp:
        r["weight"].pop("retro", None)
    return cp, apply_retro(cp, load_retro())


def effective_view(line: dict) -> dict:
    """OPTIONAL read-time view only (open question 1, defaulted): landing 0-3 and retro 0.0-1.0 stay separate in
    storage; this never gets written. effective = max(landing/3, retro). Provisional scale, Iris's, pending Drayden."""
    w = line.get("weight") or {}
    land = (w.get("weight") or 0) / 3.0
    retro = (w.get("retro") or {}).get("score")
    return {"landing_norm": round(land, 3), "retro": retro,
            "effective": round(max(land, float(retro or 0)), 3), "note": "read-time view only; not stored"}


def _epoch_safe(t) -> float:
    try:
        return datetime.fromisoformat(t or "").timestamp()
    except Exception:
        return 0.0


def time_order(lines: list[dict]) -> list[dict]:
    """Display/segment order: (time, n). Append order in the file is never rewritten."""
    def k(r):
        try:
            return (datetime.fromisoformat(r.get("time") or "").timestamp(), r.get("n") or 0)
        except Exception:
            return (0, r.get("n") or 0)
    return sorted(lines, key=k)


def write_meta_view(lines: list[dict], packet: dict, source_rows: int | None = None, mode: str = "live") -> dict:
    """Meta + view from the live thread (append order in the file; pointer and segments in time order)."""
    body_sha = hashlib.sha256(C.WARM.read_bytes()).hexdigest() if C.WARM.exists() else None
    ordered = time_order(lines)
    view_lines, retro = with_overlays(ordered)
    segs = segments(ordered)
    ends = [r for r in ordered if r["kind"] == "end"]
    # literal call-file turns can carry a time a moment after the capture's end notice; they never reopen a call
    last_call = next((r for r in reversed(ordered) if r["surface"] == "call" and r.get("kind") != "turn"), None)
    last_chat = next((r for r in reversed(ordered) if r["surface"] == "chat"), None)
    bm = C.read_json(C.CHAT_ARCHIVE / "bookmark.json", {}) or {}
    ep = C.EPICENTER.read_bytes() if C.EPICENTER.exists() else b""
    cc = packet.get("chat_carry") or {}
    pointer = {
        "chain_cycle": packet.get("cycle"), "chain_sha": packet.get("sha"), "chain_prev": packet.get("chain"),
        "chain_written_at": packet.get("written_at"), "chain_session": packet.get("session"),
        "last_call_end": ({"n": ends[-1]["n"], "time": ends[-1]["time"], "entry_id": ends[-1]["source"].get("entry_id")}
                          if ends else None),
        "last_call_line": ({"n": last_call["n"], "time": last_call["time"], "kind": last_call["kind"],
                            "entry_id": last_call["source"].get("entry_id")} if last_call else None),
        "last_call_open": bool(last_call and last_call["kind"] != "end"),
        "last_chat_line": ({"n": last_chat["n"], "time": last_chat["time"], "address": last_chat["source"].get("address")}
                           if last_chat else None),
        "chat_bookmark": bm.get("sources"),
        "resume_from_n": (ends[-1]["n"] + 1) if ends else 1,
        "note": "Chat after the bookmark is not in this thread until Iris's own catch-up archives it.",
    }
    by_role = {}
    for r in lines:
        by_role[r["role"]] = by_role.get(r["role"], 0) + 1
    counts = {"lines": len(lines), "by_role": by_role,
              "by_surface": {s: sum(1 for r in lines if r["surface"] == s) for s in ("call", "chat")},
              "source_rows": source_rows, "segments": len(segs),
              "weighted_lines": sum(1 for r in lines if r["weight"]["level"]),
              "landed_live": sum(1 for r in lines if r.get("landed") == "live"),
              "landed_reconcile": sum(1 for r in lines if r.get("landed") == "reconcile"),
              "literal_turns": sum(1 for r in lines if r.get("fidelity") == "literal"),
              "superseded_relays": len(((C.read_json(C.SUPERSEDES, {}) or {}).get("supersedes") or {})),
              "retro": retro, "bytes": C.WARM.stat().st_size if C.WARM.exists() else 0}
    meta = {"schema": 2, "built_at": C.now_s(), "built_by": f"thread holder demon ({mode})",
            "warm_thread": str(C.WARM), "warm_thread_sha256": body_sha,
            "order": "file = append order (live intake); pointer/segments/view = (time, n)",
            "pointer": pointer, "counts": counts, "segments": segs,
            "packet_view": {"his_last": packet.get("his_last"), "my_last": packet.get("my_last"),
                            "final_exchange": cc.get("final_exchange"),
                            "recent_raw_lines": (packet.get("recent_raw") or {}).get("lines"),
                            "note": "verbatim from the packet; the chain's own view"},
            "epicenter": {"path": str(C.EPICENTER), "sha256_16": hashlib.sha256(ep).hexdigest()[:16],
                          "bytes": len(ep), "text": ep.decode("utf-8", errors="replace")},
            "sources": {"call_capture": str(C.CAPTURE), "capture_days": CAPTURE_DAYS,
                        "chat_archive": str(C.CHAT_ARCHIVE / "stretches"), "chain": str(C.CHAIN),
                        "tap_spool": str(C.TAP_SPOOL)}}
    C.write_json(C.WARM_META, meta)
    tail = view_lines[-60:]
    superseded = set(((C.read_json(C.SUPERSEDES, {}) or {}).get("supersedes") or {}).keys())
    v = [f"# Warm thread — held from the inside (updated {meta['built_at']}, {mode})",
         f"Chain cycle {pointer['chain_cycle']} sha {pointer['chain_sha']} (prev {pointer['chain_prev']}), "
         f"written {pointer['chain_written_at']}, session {pointer['chain_session']}.",
         f"Last call end: {pointer['last_call_end']}. Last chat line: {pointer['last_chat_line']}.",
         f"{counts['lines']} lines verbatim ({counts['by_surface']}), {counts['weighted_lines']} carried weight on landing, "
         f"{counts['landed_live']} landed live. Relay lines are the call agent's account of Drayden's words, not his "
         "literal words; where the official call record was readable, his exact words land as {literal} turns and the relay "
         "row is marked {superseded by literal}. Iris lines are her written replies on the call, plus her spoken turns "
         "({literal}, variant spoken) from the official record when it exists.", "",
         "## Last 60 lines, verbatim (time order)"]
    for r in tail:
        w = f" {{imp:{r['weight']['level']} {'+'.join(r['weight']['kinds'])}}}" if r["weight"]["level"] else ""
        if r["weight"].get("retro"):
            w += f" {{retro:{r['weight']['retro']['score']}}}"
        mk = (r.get("landing_ext") or {}).get("markers")
        if mk:
            w += f" {{mark:{'+'.join(mk)}}}"
        if r.get("late"):
            w += " {late}"
        if r.get("fidelity") == "literal":
            w += " {literal}"
        if r["key"] in superseded:
            w += " {superseded by literal}"
        v.append(f"- [{r['n']}] {r['time']} {r['surface']} {r['role']}{w}: {r['text']}")
    C.atomic_write(C.WARM_VIEW, ("\n".join(v) + "\n").encode("utf-8"))
    return meta


def build(packet: dict, state: dict) -> dict:
    """Full rebuild INTO the live file. Since the live intake (Dec 5, 2026) this runs only when the live file is
    missing (first boot / lost file). On every chain cycle the demon runs reconcile.run() instead (warm/reconcile/)."""
    lines, nrows = rebuild_lines()
    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in lines).encode("utf-8")
    C.atomic_write(C.WARM, body)
    return write_meta_view(lines, packet, nrows, mode="full rebuild")
