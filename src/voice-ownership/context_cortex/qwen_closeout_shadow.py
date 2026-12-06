#!/usr/bin/env python3
"""Qwen close-out waiter (SHADOW ONLY).

ROLE (2026-11-28 10:54 PM MST, Drayden, live call 77659293): cortex_config.json "between_call_role" =
"evaluate_adjust": after each call closes, Qwen reviews that call's context packages and proposes rule adjustments
for the live assembler (live_cortex/evaladj.py: allowlist + bounds + mechanical checks gate; adopted next call via
live_cortex/adjustments/active_rules.json). The line-picking replay described below is kept for "line_picking".

Qwen3-4B (the existing after-processor: 12-pick cap, reason codes,
require_recent) receives the same sources that context_packager.build_packet
uses, built from a closed call's real turns. It runs beside the code packet;
output is logged for comparison. It never feeds the live path:
cortex_config.json shadow_enabled_live and use_for_live_packets stay false,
and this program does not change live packets, closeout.py, or raw transcripts.

Trigger: an independent waiter watches last_call_closed.json and new SUMMARIES
headings, and also accepts an explicit enqueue (hook the close-out worker can
call later without this file editing closeout.py):

    from context_cortex.qwen_closeout_shadow import enqueue_closed_call
    enqueue_closed_call(call_id, source="closeout")

Guards: llama-server starts only when no call is live and audio is not RED,
after a short all-clear window, at nice 19 / 2 threads (run_low.sh). If a call
or RED appears mid-run, the server is stopped and work waits.

Usage:
  qwen_closeout_shadow.py start|stop|status|run
  qwen_closeout_shadow.py enqueue CALL_ID
  qwen_closeout_shadow.py dry-run --out DIR [--call CALL_ID] [--max-turns N]
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VO = HERE.parent
sys.path.insert(0, str(VO))
from context_packager import levers as LV  # noqa: E402
from context_cortex import cortex as C  # noqa: E402

IRIS = Path("/workspace/iris")
HOT = IRIS / "ai-memory" / "hot"
SUMMARIES = IRIS / "ai-memory" / "transcripts" / "summaries" / "SUMMARIES.md"
CLOSE_FLAG = HOT / "last_call_closed.json"
TURNS_DIR = IRIS / "jobs" / "rolling-follower" / "state"
REVIEWS = IRIS / "reviews"
STATUS = IRIS / "alerts" / "status.json"
CFG_PATH = HERE / "cortex_config.json"
LABELS_PATH = HERE / "shadow_logs" / "needed_lines_labels.json"
SEED_CALLS = ("f509a432", "5221603d")  # oldest first
MAX_TURNS_PER_CALL = 20
HEADING_RE = re.compile(
    r"^## relay-([0-9a-f]{8})\s*\|\s*(.+?)\s+to\s+(.+?)\s*$", re.I
)
CALL_TAG_RE = re.compile(r"<([0-9a-f]{8})\b", re.I)

# Overridable for tests and dry-run (never points at a live log dir unless default).
def log_dir() -> Path:
    return Path(os.environ.get("QWEN_SHADOW_DIR", str(HERE / "shadow_logs" / "qwen_closeout")))


def paths(root: Path | None = None) -> dict[str, Path]:
    d = root or log_dir()
    d.mkdir(parents=True, exist_ok=True)
    return {
        "dir": d,
        "queue": d / "queue.json",
        "processed": d / "processed.json",
        "cursor": d / "cursor.json",
        "state": d / "waiter_state.json",
        "pid": d / "waiter.pid",
        "lock": d / "waiter.lock",
        "log": d / "waiter.log",
        "stdout": d / "waiter_stdout.log",
        "health": d / "health.json",
        "turns": d / "turns.jsonl",
        "summaries": d / "summaries",
        "stop": d / "QWEN_SHADOW_STOP",
        "guard_stop": d / "QWEN_GUARD_STOP",
        "llama_log": d / "llama_server.log",
    }


# ---------------------------------------------------------------------------
# tiny IO
# ---------------------------------------------------------------------------
def now_mst() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S MST")


def read_json(p: Path, default):
    try:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def wlog(msg: str, p: Path | None = None) -> None:
    line = f"{now_mst()} {msg}"
    print(line, flush=True)
    logp = p or paths()["log"]
    logp.parent.mkdir(parents=True, exist_ok=True)
    with logp.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


# ---------------------------------------------------------------------------
# live-path guard: never flip or rely on live flags being on
# ---------------------------------------------------------------------------
def live_flags() -> dict:
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    return {
        "shadow_enabled_live": bool(cfg.get("shadow_enabled_live")),
        "use_for_live_packets": bool(cfg.get("use_for_live_packets")),
    }


def assert_shadow_only() -> None:
    flags = live_flags()
    if flags["shadow_enabled_live"] or flags["use_for_live_packets"]:
        raise RuntimeError(
            "refusing to run: cortex live flags are on, "
            f"{flags}; this shadow test must not affect the live path"
        )


# ---------------------------------------------------------------------------
# truncated-JSON salvage (300-token cap left some baseline rows unusable)
# ---------------------------------------------------------------------------
def parse_model_json(txt: str) -> tuple[dict | None, str]:
    """Parse model JSON; if truncated, salvage complete fields. Never raises."""
    if not txt or not str(txt).strip():
        return None, "empty"
    raw = str(txt).strip()
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj, "ok"
        return None, "not_object"
    except json.JSONDecodeError:
        pass
    repaired = _repair_truncated_json(raw)
    if repaired is not None:
        return repaired, "repaired_truncated"
    return None, "failed"


def _scan_stack(s: str) -> tuple[bool, list[str], int]:
    """Return (in_string, stack_of_closers, last_safe_cut). last_safe_cut is a
    position where we can truncate and drop an incomplete trailing item."""
    in_str = False
    escape = False
    stack: list[str] = []
    last_safe = 0
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if in_str:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            stack.append("}")
        elif c == "[":
            stack.append("]")
        elif c in "}]":
            if stack and c == stack[-1]:
                stack.pop()
                last_safe = i + 1
        elif c == "," and stack:
            last_safe = i
        i += 1
    return in_str, stack, last_safe


def _repair_truncated_json(s: str) -> dict | None:
    in_str, stack, last_safe = _scan_stack(s)
    if in_str or (stack and last_safe > 0):
        cut = s[:last_safe].rstrip()
        if cut.endswith(","):
            cut = cut[:-1].rstrip()
        in_str, stack, _ = _scan_stack(cut)
        if in_str:
            return None
        s = cut + "".join(reversed(stack))
    else:
        if in_str:
            s = s + '"'
            in_str, stack, _ = _scan_stack(s)
        s = s + "".join(reversed(stack))
    try:
        obj = json.loads(s)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    # Drop incomplete compress items left by a mid-object cut.
    if isinstance(obj.get("compress"), list):
        obj["compress"] = [
            c for c in obj["compress"]
            if isinstance(c, dict) and c.get("id") and "text" in c
        ]
    if "order" in obj and not isinstance(obj.get("order"), list):
        return None
    return obj


def call_model_repaired(static, suffix, sch, timeout):
    """Wrap C.call_model: salvage truncated JSON instead of falling back immediately."""
    out, info = C.call_model(static, suffix, sch, timeout)
    if out is not None:
        info.setdefault("parse", "ok")
        return out, info
    raw = info.get("raw")
    if raw:
        repaired, note = parse_model_json(raw)
        if repaired is not None:
            info["ok"] = True
            info["parse"] = note
            info.pop("error", None)
            return repaired, info
        info["parse"] = note
    else:
        info["parse"] = "no_raw"
    return out, info


# ---------------------------------------------------------------------------
# close-out discovery and queue (independent of closeout.py)
# ---------------------------------------------------------------------------
def enqueue_closed_call(call_id: str, *, source: str = "hook", ended_at: str | None = None,
                        root: Path | None = None) -> dict:
    """Hook for a later close-out worker. Queues a closed call; does not run Qwen
    and does not touch the live path. closeout.py is not imported or edited."""
    call_id = (call_id or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}", call_id):
        raise ValueError(f"bad call_id: {call_id!r}")
    p = paths(root)
    q = read_json(p["queue"], {"calls": []})
    done = read_json(p["processed"], {"calls": {}})
    ids = [c.get("call_id") for c in q.get("calls") or []]
    if call_id in ids or call_id in (done.get("calls") or {}):
        return {"queued": False, "reason": "already", "call_id": call_id}
    rec = {"call_id": call_id, "source": source, "enqueued_at": now_mst(),
           "ended_at": ended_at}
    q.setdefault("calls", []).append(rec)
    write_json(p["queue"], q)
    return {"queued": True, "call_id": call_id, "source": source}


def _drop_queued(call_id: str, root: Path | None = None) -> None:
    p = paths(root)
    q = read_json(p["queue"], {"calls": []})
    q["calls"] = [c for c in (q.get("calls") or []) if c.get("call_id") != call_id]
    write_json(p["queue"], q)


def mark_processed(call_id: str, summary: dict, root: Path | None = None) -> None:
    p = paths(root)
    done = read_json(p["processed"], {"calls": {}})
    done.setdefault("calls", {})[call_id] = {"at": now_mst(), "summary": summary}
    write_json(p["processed"], done)
    _drop_queued(call_id, root)


def pending_calls(root: Path | None = None) -> list[dict]:
    p = paths(root)
    q = read_json(p["queue"], {"calls": []})
    return list(q.get("calls") or [])


def parse_summaries(text: str | None = None) -> list[dict]:
    raw = text if text is not None else (
        SUMMARIES.read_text(encoding="utf-8", errors="replace") if SUMMARIES.exists() else ""
    )
    out = []
    for line in raw.splitlines():
        m = HEADING_RE.match(line.strip())
        if m:
            out.append({"call_id": m.group(1).lower(), "started": m.group(2).strip(),
                        "ended": m.group(3).strip()})
    return out


def read_close_flag() -> dict | None:
    try:
        if CLOSE_FLAG.exists():
            return json.loads(CLOSE_FLAG.read_text(encoding="utf-8"))
    except Exception:
        return None
    return None


def discover_new_closeouts(root: Path | None = None) -> list[dict]:
    """Compare close-flag and SUMMARIES against the cursor; enqueue anything new.
    On first run, records the current cursor so history is not auto-queued
    (seeds are added separately)."""
    p = paths(root)
    cur = read_json(p["cursor"], None)
    flag = read_close_flag() or {}
    headings = parse_summaries()
    heading_ids = [h["call_id"] for h in headings]
    flag_id = (flag.get("call_id") or "").lower()
    flag_set = flag.get("set_at") or flag.get("ended_iso") or ""
    if cur is None:
        write_json(p["cursor"], {
            "flag_id": flag_id, "flag_set": flag_set,
            "headings": heading_ids, "at": now_mst(),
        })
        return []
    new: list[dict] = []
    if flag_id and (flag_id != cur.get("flag_id") or flag_set != cur.get("flag_set")):
        new.append({"call_id": flag_id, "source": "last_call_closed",
                    "ended_at": flag.get("ended_at")})
    seen = set(cur.get("headings") or [])
    for h in headings:
        if h["call_id"] not in seen:
            new.append({"call_id": h["call_id"], "source": "summaries",
                        "ended_at": h.get("ended")})
    write_json(p["cursor"], {
        "flag_id": flag_id or cur.get("flag_id"),
        "flag_set": flag_set or cur.get("flag_set"),
        "headings": heading_ids or cur.get("headings"),
        "at": now_mst(),
    })
    enqueued = []
    for rec in new:
        r = enqueue_closed_call(rec["call_id"], source=rec["source"],
                                ended_at=rec.get("ended_at"), root=root)
        if r.get("queued"):
            enqueued.append(r)
    return enqueued


def seed_queue(root: Path | None = None, seeds: tuple[str, ...] = SEED_CALLS) -> list[dict]:
    out = []
    for cid in seeds:
        r = enqueue_closed_call(cid, source="seed", root=root)
        if r.get("queued"):
            out.append(r)
    return out


# ---------------------------------------------------------------------------
# source reconstruction for a closed call (read-only on memory and turns)
# ---------------------------------------------------------------------------
def turns_path(call_id: str) -> Path:
    return TURNS_DIR / f"{call_id}.turns.jsonl"


def load_turns(call_id: str) -> list[dict]:
    p = turns_path(call_id)
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def previous_call_id(call_id: str) -> str | None:
    heads = parse_summaries()
    ids = [h["call_id"] for h in heads]
    if call_id in ids:
        i = ids.index(call_id)
        return ids[i - 1] if i else None
    # fallback: turns files older than this one, by mtime
    this = turns_path(call_id)
    if not this.exists():
        return None
    older = sorted(
        (q for q in TURNS_DIR.glob("*.turns.jsonl") if q != this),
        key=lambda q: q.stat().st_mtime,
    )
    prior = [q for q in older if q.stat().st_mtime <= this.stat().st_mtime]
    if not prior:
        return None
    return prior[-1].name.split(".")[0]


def later_call_ids(call_id: str) -> set[str]:
    heads = parse_summaries()
    ids = [h["call_id"] for h in heads]
    if call_id in ids:
        return set(ids[ids.index(call_id):])
    return {call_id}


def _preedit_hot(call_id: str, name: str) -> Path | None:
    reviews = sorted(REVIEWS.glob(f"closeout-{call_id}-*"))
    for rev in reversed(reviews):
        drivers = sorted(rev.glob("driver-*"), key=lambda p: p.name, reverse=True)
        for drv in drivers:
            p = drv / "pre-edit-copies" / "ai-memory" / "hot" / name
            if p.is_file():
                return p
    return None


def _backup_before(name: str, before_unix: float | None) -> Path | None:
    cands = []
    for p in HOT.glob(f"{name}.backup-*"):
        try:
            mt = p.stat().st_mtime
        except OSError:
            continue
        if before_unix is None or mt <= before_unix:
            cands.append((mt, p))
    if not cands:
        return None
    cands.sort()
    return cands[-1][1]


def _parse_backup_stamp(path: Path) -> float | None:
    """Best-effort timestamp from a backup filename (the moment the copy was taken)."""
    import datetime
    name = path.name
    m = re.search(r"backup-(\d{8})-(\d{4})", name)
    if m:
        try:
            return datetime.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M").timestamp()
        except ValueError:
            pass
    m = re.search(r"backup-(\d{4})-(\d{2})-(\d{2})-(\d{4})", name)
    if m:
        try:
            return datetime.datetime.strptime("".join(m.groups()), "%Y%m%d%H%M").timestamp()
        except ValueError:
            pass
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _call_end_unix(call_id: str) -> float | None:
    p = turns_path(call_id)
    if p.exists():
        return p.stat().st_mtime
    return None


def _closeout_unix(call_id: str) -> float | None:
    reviews = sorted(REVIEWS.glob(f"closeout-{call_id}-*"))
    if reviews:
        return reviews[0].stat().st_mtime
    return None


def resolve_hot_text(name: str, call_id: str, base: dict) -> tuple[str, str]:
    """Pick the most faithful on-disk copy of a hot file for this closed call.

    Prefer a pre-close-out backup whose filename stamp is after the call started
    (or the last write before the call) and at or before this call's close-out.
    Otherwise use the close-out review pre-edit copy (state when close-out
    started, which is what was live during a promptly closed call). Last, the
    current load_sources value.
    """
    end_u = _call_end_unix(call_id)
    close_u = _closeout_unix(call_id)
    upper = close_u or time.time()
    lower = (end_u - 12 * 3600) if end_u else 0.0
    # A *pre-*closeout* backup is a snapshot of the live file just before a
    # delayed close-out batch rewrote it; use it when the call ended first.
    named = []
    other = []
    for pth in HOT.glob(f"{name}.backup-*"):
        stamp = _parse_backup_stamp(pth)
        if stamp is None or stamp > upper:
            continue
        item = (stamp, pth)
        if "pre-" in pth.name and "closeout" in pth.name and (end_u is None or stamp >= (end_u - 12 * 3600)):
            named.append(item)
        elif lower <= stamp <= upper:
            other.append(item)
    if named:
        named.sort()
        bak = named[-1][1]
        return bak.read_text(encoding="utf-8", errors="replace"), f"backup:{bak.name}"
    pre = _preedit_hot(call_id, name)
    if pre is not None:
        return pre.read_text(encoding="utf-8", errors="replace"), f"preedit:{pre}"
    if other:
        other.sort()
        bak = other[-1][1]
        return bak.read_text(encoding="utf-8", errors="replace"), f"backup:{bak.name}"
    key = name.replace(".md", "").replace(".txt", "")
    return (base.get(key) or ""), "live_load_sources"


def filter_pinned(text: str, drop_ids: set[str]) -> str:
    keep = []
    for line in text.splitlines():
        tags = {t.lower() for t in CALL_TAG_RE.findall(line)}
        if tags & drop_ids:
            continue
        keep.append(line)
    return "\n".join(keep)


def recent_text(prev_id: str | None) -> str:
    if not prev_id:
        return "# RECENT VERBATIM (no previous call found)\n"
    rows = load_turns(prev_id)[-6:]
    lines = ["# RECENT VERBATIM (close-out shadow reconstruction)",
             f"## Last {len(rows)} turns of call {prev_id}"]
    for x in rows:
        lines.append(f"{x.get('stamp','')} {x.get('speaker','')}: {str(x.get('text') or '')[:600]} <{prev_id}>")
    return "\n".join(lines)


def epicenter_text(call_id: str, rows: list[dict], i: int) -> str:
    prior = rows[max(0, i - 6):i]
    out = [f"# EPICENTER (close-out shadow, call {call_id}, entries before the ask)"]
    start = max(0, i - 6) + 1
    for k, x in enumerate(prior, start):
        t = str(x.get("text") or "")[:500]
        sp, st = x.get("speaker", ""), x.get("stamp", "")
        if sp == "Drayden":
            out.append(f"E{call_id}-{k:02d} {sp} {st} \"{t}\"")
        else:
            out.append(f"E{call_id}-{k:02d} {sp} {st} spoken: {t}")
    return "\n".join(out)


def pick_ask_indices(rows: list[dict], cap: int = MAX_TURNS_PER_CALL) -> list[int]:
    user = [i for i, r in enumerate(rows)
            if r.get("speaker") == "Drayden" and str(r.get("text") or "").strip()]
    if len(user) <= cap:
        return user
    if cap <= 1:
        return [user[-1]]
    out, seen = [], set()
    for k in range(cap):
        j = user[round(k * (len(user) - 1) / (cap - 1))]
        if j not in seen:
            seen.add(j)
            out.append(j)
    return out


def build_call_turns(call_id: str, max_turns: int = MAX_TURNS_PER_CALL) -> list[dict]:
    """Reconstruct per-turn sources the way replay_prep does, for any closed call."""
    rows = load_turns(call_id)
    if not rows:
        return []
    base = LV.load_sources()
    prev = previous_call_id(call_id)
    drop = later_call_ids(call_id)
    wwa, wwa_src = resolve_hot_text("where_we_are.md", call_id, base)
    pinned_raw, pinned_src = resolve_hot_text("pinned.md", call_id, base)
    # Prefer pinned.md.prev when the live/pre-edit file already has this call's lines
    # and no better backup was used; filter anyway.
    if pinned_src == "live_load_sources" and (HOT / "pinned.md.prev").is_file():
        pinned_raw = (HOT / "pinned.md.prev").read_text(encoding="utf-8", errors="replace")
        pinned_src = "pinned.md.prev"
    pinned = filter_pinned(pinned_raw, drop)
    ps, ps_src = resolve_hot_text("present_shape.md", call_id, base)
    recent = recent_text(prev)
    idxs = pick_ask_indices(rows, max_turns)
    turns = []
    for i in idxs:
        src = dict(base)
        src["pinned"] = pinned
        src["where_we_are"] = wwa.strip()
        src["present_shape"] = ps
        src["recent_turns"] = recent
        src["epicenter"] = epicenter_text(call_id, rows, i)
        reply = rows[i + 1]["text"] if i + 1 < len(rows) else ""
        turns.append({
            "key": f"{call_id}#{i}",
            "call": call_id,
            "i": i,
            "ask": rows[i]["text"],
            "reply": reply,
            "sources": src,
            "source_notes": {
                "where_we_are": wwa_src,
                "pinned": pinned_src,
                "present_shape": ps_src,
                "previous_call": prev,
            },
        })
    return turns


# ---------------------------------------------------------------------------
# scoring / logging
# ---------------------------------------------------------------------------
def ids_in(text: str, pool) -> list[str]:
    return [l.id for l in pool if l.source != "epicenter" and l.text.strip() and l.text.strip() in (text or "")]


def recall(groups, ids) -> float | None:
    if not groups:
        return None
    return round(sum(1 for g in groups if any(i in ids for i in g)) / len(groups), 2)


def overlap(a, b) -> float | None:
    sa, sb = set(a or []), set(b or [])
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return round(len(sa & sb) / len(sa | sb), 3)


def load_labels() -> dict:
    return read_json(LABELS_PATH, {})


def summarize_call(call_id: str, recs: list[dict]) -> dict:
    cx = [r for r in recs if r.get("used") == "cortex"]
    fb = [r for r in recs if r.get("used") != "cortex"]
    lats = [r["latency_s"] for r in recs if isinstance(r.get("latency_s"), (int, float))]
    ov = [r["overlap"] for r in recs if r.get("overlap") is not None]
    scored = [r for r in recs if r.get("needed")]
    def mean(xs):
        return round(sum(xs) / len(xs), 3) if xs else None
    return {
        "call_id": call_id,
        "at": now_mst(),
        "n_turns": len(recs),
        "n_cortex": len(cx),
        "n_fallback": len(fb),
        "n_repaired": sum(1 for r in recs if str(r.get("parse") or "").startswith("repaired")),
        "mean_overlap": mean(ov),
        "mean_recall_code": mean([r["recall_code"] for r in scored if r.get("recall_code") is not None]),
        "mean_recall_cortex": mean([r["recall_cortex"] for r in scored if r.get("recall_cortex") is not None]),
        "lat_mean": mean(lats),
        "keys": [r.get("key") for r in recs],
        "valid_flags": [r.get("used") == "cortex" for r in recs],
    }


def record_turn(rec: dict, root: Path | None = None) -> None:
    p = paths(root)
    with p["turns"].open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


# ---------------------------------------------------------------------------
# one-turn and one-call runners (model is injectable for dry-run / tests)
# ---------------------------------------------------------------------------
def run_one_turn(t: dict, lev, labels: dict, caller) -> dict:
    res, det, extra = C.shadow_build(t["ask"], t["sources"], lev, caller=caller)
    pool = extra.get("pool") or C.build_pool(t["sources"])
    det_ids = ids_in(det.payload, pool)
    cx_ids = [i for i in res.included_ids if not i.startswith("E")] if res.used == "cortex" else det_ids
    g = labels.get(t["key"], [])
    parse = (res.model or {}).get("parse") or ("ok" if res.used == "cortex" else "fallback")
    rec = {
        "key": t["key"],
        "call": t["call"],
        "at": now_mst(),
        "used": res.used,
        "fallback": res.used != "cortex",
        "parse": parse,
        "reasons": res.reasons,
        "pick_reasons": res.pick_reasons or (res.model or {}).get("pick_reasons") or [],
        "flags": res.flags,
        "checks": res.checks,
        "latency_s": (res.model or {}).get("latency_s"),
        "det_tokens": det.est_tokens,
        "cortex_tokens": res.tokens,
        "det_ids": det_ids,
        "cortex_ids": cx_ids,
        "only_cortex": [i for i in cx_ids if i not in det_ids],
        "only_code": [i for i in det_ids if i not in cx_ids],
        "overlap": overlap(det_ids, cx_ids),
        "needed": g,
        "recall_code": recall(g, det_ids),
        "recall_cortex": recall(g, cx_ids),
        "error": (res.model or {}).get("error"),
        "wwa_in_code": "where_we_are" in (det.payload or "") or bool(
            getattr(det, "sections", None) and "where_we_are" in str(getattr(det, "sections", ""))
        ),
        "wwa_tokens_src": LV.est_tokens(t["sources"].get("where_we_are") or "") if hasattr(LV, "est_tokens") else None,
        "code_tokens_total": det.est_tokens,
        "source_notes": t.get("source_notes"),
        "live_flags": live_flags(),
    }
    # More reliable where_we_are presence: any W-id in the code packet, or the section body.
    rec["wwa_in_code"] = any(i.startswith("W") for i in det_ids) or (
        (t["sources"].get("where_we_are") or "").strip()[:80] in (det.payload or "")
    )
    rec["code_section_present"] = {
        "where_we_are": rec["wwa_in_code"],
        "n_w": sum(1 for i in det_ids if i.startswith("W")),
        "n_p": sum(1 for i in det_ids if i.startswith("P")),
        "n_r": sum(1 for i in det_ids if i.startswith("R")),
    }
    return rec


def mock_caller_from_sources(static, suffix, sch, timeout):
    """Deterministic stand-in used by dry-run and unit tests. No llama, no network."""
    ids = list((sch.get("properties") or {}).get("order", {}).get("items", {}).get("enum") or [])
    codes = list((sch.get("properties") or {}).get("reasons", {}).get("items", {}).get("properties", {})
                 .get("code", {}).get("enum") or ["topic_support"])
    recents = [i for i in ids if i.startswith("R")]
    rest = [i for i in ids if not i.startswith("R")]
    order = (recents[-1:] + rest)[:12] if recents else rest[:12]
    reasons = [{"id": i, "code": codes[n % len(codes)]} for n, i in enumerate(order)]
    out = {"order": order, "reasons": reasons, "compress": [], "tone": "dry-run mock"}
    return out, {"ok": True, "latency_s": 0.01, "parse": "mock", "raw": json.dumps(out)}


# ---------------------------------------------------------------------------
# process / server guards (never start llama while a call is live or audio is RED)
# ---------------------------------------------------------------------------
def status() -> dict:
    try:
        s = json.loads(STATUS.read_text(encoding="utf-8"))
        age = time.time() - float(s.get("updated_unix") or 0)
        s["_age_s"] = round(age, 1)
        s["_stale"] = age > 180
        return s
    except Exception as e:
        return {"call_live": True, "active_red": True, "_stale": True, "_err": str(e)}


def unsafe_reason() -> str | None:
    s = status()
    if s.get("_stale"):
        return f"stale_or_unreadable status age={s.get('_age_s')} err={s.get('_err')}"
    if s.get("call_live"):
        return f"call_live evidence={s.get('call_evidence')}"
    if s.get("active_red") or s.get("supervisor_red"):
        return f"audio_red active_red={s.get('active_red')} supervisor_red={s.get('supervisor_red')}"
    return None


def safe_confirmed(seconds: int = 10) -> str | None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        r = unsafe_reason()
        if r:
            return r
        time.sleep(min(2, max(0.2, deadline - time.time())))
    return unsafe_reason()


def llama_pids() -> list[int]:
    out = subprocess.run(
        ["pgrep", "-f", str(HERE) + "/runtime/"],
        capture_output=True, text=True,
    ).stdout.split()
    return [int(p) for p in out if p.isdigit() and int(p) != os.getpid()]


def server_healthy() -> bool:
    try:
        r = subprocess.run(
            ["curl", "-sf", "--max-time", "2", "http://127.0.0.1:18931/health"],
            capture_output=True, text=True,
        )
        return r.returncode == 0
    except Exception:
        return False


def stop_server() -> None:
    pids = llama_pids()
    for p in pids:
        try:
            os.kill(p, signal.SIGTERM)
        except Exception:
            pass
    time.sleep(1)
    for p in llama_pids():
        try:
            os.kill(p, signal.SIGKILL)
        except Exception:
            pass


def start_guard(p: dict) -> None:
    if unsafe_reason():
        return
    env = os.environ.copy()
    env["GUARD_CALL_LIVE"] = "1"
    gs = p["guard_stop"]
    if gs.exists():
        gs.unlink()
    already = subprocess.run(["pgrep", "-f", "audio_guard.py"], capture_output=True, text=True).stdout.split()
    if already:
        return
    with (p["dir"] / "audio_guard.out").open("a", encoding="utf-8") as out:
        subprocess.Popen(
            ["nice", "-n", "19", "ionice", "-c3", sys.executable, "-u",
             str(HERE / "audio_guard.py"), str(gs)],
            cwd=str(HERE), env=env, stdout=out, stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def stop_guard(p: dict) -> None:
    p["guard_stop"].write_text(f"qwen close-out shadow stopping guard {now_mst()}\n")
    time.sleep(1)


def start_server(p: dict) -> bool:
    if server_healthy():
        return True
    stop_server()
    llama = HERE / "runtime" / "llama-b12823" / "llama-server"
    model = HERE / "models" / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
    cmd = [
        str(HERE / "run_low.sh"), str(llama),
        "-m", str(model), "-t", "2", "-c", "8192", "--port", "18931", "-np", "1",
    ]
    with p["llama_log"].open("a", encoding="utf-8") as out:
        out.write(f"\n----- start {now_mst()} -----\n")
        out.flush()
        subprocess.Popen(cmd, cwd=str(HERE), stdout=out, stderr=subprocess.STDOUT,
                         start_new_session=True)
    for _ in range(90):
        r = unsafe_reason()
        if r:
            wlog(f"became unsafe during model load: {r}; stopping server", p["log"])
            stop_server()
            return False
        if server_healthy():
            return True
        time.sleep(2)
    wlog("llama-server failed to become healthy within 180s", p["log"])
    stop_server()
    return False


def set_state(p: dict, **kw) -> None:
    st = {"at": now_mst(), "pid": os.getpid(), **kw,
          "queued": [c.get("call_id") for c in pending_calls(p["dir"])],
          "live_flags": live_flags()}
    prev = read_json(p["state"], {})
    if isinstance(prev, dict):
        prev.update(st)
        st = prev
    write_json(p["state"], st)
    write_json(p["health"], {
        "pid": os.getpid(), "at": now_mst(), "at_unix": time.time(),
        "state": st.get("state"), "reason": st.get("reason"),
        "queued": st.get("queued"),
    })


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def this_pid_cmdline(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().find(b"qwen_closeout_shadow.py") >= 0
    except (OSError, ValueError):
        return False


# ---------------------------------------------------------------------------
# waiter loop
# ---------------------------------------------------------------------------
def between_call_role() -> str:
    """cortex_config.json "between_call_role": "evaluate_adjust" (2026-11-28 10:54 PM MST, Drayden, live call
    77659293) or "line_picking" (the old context-selector replay, kept but unused)."""
    try:
        return json.loads(CFG_PATH.read_text(encoding="utf-8")).get("between_call_role", "line_picking")
    except Exception:
        return "line_picking"


def _evaladj():
    import importlib.util as _u
    f = VO / "live_cortex" / "evaladj.py"
    sp = _u.spec_from_file_location("iris_evaladj", f)
    m = _u.module_from_spec(sp)
    sys.modules["iris_evaladj"] = m
    sp.loader.exec_module(m)
    return m


def process_call_evaladj(call_id: str, p: dict, caller) -> dict | None:
    """Evaluate-and-adjust role: Qwen reviews the just-finished call's packages and proposes assembler rule changes;
    live_cortex/evaladj.py runs the allowlist/bounds/tests gate and writes the active-rules file the next call reads.
    No line-picking, no label scoring."""
    EA = _evaladj()
    real = caller is call_model_repaired
    saved = {k: os.environ.get(k) for k in ("EVALADJ_DIR", "ACTIVE_RULES_PATH")}
    if not real:   # mock/test runs never touch the live adjustments dir or active-rules file
        os.environ["EVALADJ_DIR"] = str(p["dir"] / "evaladj_mock")
        os.environ["ACTIVE_RULES_PATH"] = str(p["dir"] / "evaladj_mock" / "active_rules.json")
    try:
        run = EA.process_call(call_id, EA.call_model if real else EA.mock_model, run_suites=real,
                              log=lambda m: wlog(m, p["log"]))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    if run.get("interrupted"):
        return {"interrupted": True, "call_id": call_id, "reason": run.get("reason")}
    if run.get("status") == "no_data" and not run.get("window"):
        wlog(f"evaladj {call_id}: no call window yet (no SUMMARIES heading or turns file); leaving queued", p["log"])
        time.sleep(30)
        return None
    summary = {"call_id": call_id, "at": now_mst(), "role": "evaluate_adjust",
               **{k: run.get(k) for k in ("status", "n_turns", "n_asks", "n_proposals", "n_applied", "n_review",
                                          "active_version", "assessment", "elapsed_s")}}
    p["summaries"].mkdir(parents=True, exist_ok=True)
    write_json(p["summaries"] / f"{call_id}.evaladj.json", summary)
    mark_processed(call_id, summary, p["dir"])
    wlog(f"evaladj call {call_id} {run.get('status')} proposals={run.get('n_proposals')} "
         f"applied={run.get('n_applied')} review={run.get('n_review')} v={run.get('active_version')}", p["log"])
    return summary


def process_call(call_id: str, p: dict, caller, max_turns: int, labels: dict) -> dict | None:
    if between_call_role() == "evaluate_adjust":
        return process_call_evaladj(call_id, p, caller)
    # --- legacy line-picking replay (kept, unused while between_call_role is evaluate_adjust) ---
    turns = build_call_turns(call_id, max_turns=max_turns)
    if not turns:
        wlog(f"no turns found for {call_id}; leaving queued until the turns file exists", p["log"])
        return None
    lev = LV.baseline()
    recs = []
    for t in turns:
        why = unsafe_reason() if caller is call_model_repaired else None
        if why:
            wlog(f"unsafe mid-call {call_id} after {len(recs)} turns: {why}", p["log"])
            # leave the call queued; do not mark processed
            return {"interrupted": True, "call_id": call_id, "done": len(recs), "reason": why}
        rec = run_one_turn(t, lev, labels, caller)
        record_turn(rec, p["dir"])
        recs.append(rec)
        wlog(f"{rec['key']} used={rec['used']} parse={rec['parse']} overlap={rec['overlap']} "
             f"lat={rec['latency_s']} wwa={rec['wwa_in_code']}", p["log"])
    summary = summarize_call(call_id, recs)
    p["summaries"].mkdir(parents=True, exist_ok=True)
    write_json(p["summaries"] / f"{call_id}.json", summary)
    mark_processed(call_id, summary, p["dir"])
    wlog(f"call {call_id} done n={summary['n_turns']} cortex={summary['n_cortex']} "
         f"fallback={summary['n_fallback']} overlap={summary['mean_overlap']}", p["log"])
    return summary


def waiter_loop(root: Path | None = None, *, caller=call_model_repaired,
                max_turns: int = MAX_TURNS_PER_CALL, once: bool = False,
                skip_server: bool = False, confirm_s: int = 10,
                seeds: tuple[str, ...] | None = SEED_CALLS) -> int:
    assert_shadow_only()
    p = paths(root)
    p["pid"].write_text(str(os.getpid()) + "\n")
    discover_new_closeouts(p["dir"])
    seeded = seed_queue(p["dir"], seeds=seeds if seeds is not None else ())
    if seeded:
        wlog(f"seeded { [s['call_id'] for s in seeded] }", p["log"])
    set_state(p, state="waiting", reason="starting waiter; will not start llama until guards clear")
    wlog(f"qwen close-out shadow up pid={os.getpid()} queued={[c['call_id'] for c in pending_calls(p['dir'])]}",
         p["log"])
    last_unsafe = None
    last_beat = 0.0
    labels = load_labels()
    try:
        while not p["stop"].exists():
            discover_new_closeouts(p["dir"])
            pending = pending_calls(p["dir"])
            why = None if skip_server else unsafe_reason()
            if why:
                if why != last_unsafe or time.time() - last_beat > 60:
                    wlog(f"waiting: {why}; queued {[c['call_id'] for c in pending]}", p["log"])
                    set_state(p, state="waiting", reason=why)
                    last_unsafe = why
                    last_beat = time.time()
                else:
                    # Keep health.json fresh so the process is visibly alive while waiting.
                    write_json(p["health"], {
                        "pid": os.getpid(), "at": now_mst(), "at_unix": time.time(),
                        "state": "waiting", "reason": why,
                        "queued": [c.get("call_id") for c in pending],
                    })
                if not skip_server and (llama_pids() or server_healthy()):
                    wlog("unsafe while server present; stopping it", p["log"])
                    stop_server()
                if once:
                    return 0
                time.sleep(5)
                continue
            last_unsafe = None
            if not pending:
                if not skip_server and (llama_pids() or server_healthy()):
                    stop_server()
                    stop_guard(p)
                set_state(p, state="waiting", reason="queue empty; watching for the next close-out")
                if once:
                    return 0
                time.sleep(5)
                continue
            if not skip_server:
                confirm = safe_confirmed(confirm_s)
                if confirm:
                    wlog(f"clear flickered: {confirm}", p["log"])
                    set_state(p, state="waiting", reason=confirm)
                    if once:
                        return 0
                    continue
                set_state(p, state="starting", reason="guards clear; starting guard+server")
                start_guard(p)
                if not start_server(p):
                    set_state(p, state="waiting", reason="server start aborted or failed")
                    if once:
                        return 1
                    time.sleep(5)
                    continue
            rec = pending[0]
            cid = rec["call_id"]
            set_state(p, state="running", reason=f"processing {cid}")
            result = process_call(cid, p, caller, max_turns, labels)
            if result and result.get("interrupted"):
                if not skip_server:
                    stop_server()
                set_state(p, state="waiting", reason=result.get("reason"))
                if once:
                    return 0
                time.sleep(5)
                continue
            if once:
                return 0
        wlog("stop file present; exiting", p["log"])
        set_state(p, state="stopped", reason="QWEN_SHADOW_STOP")
        return 0
    except Exception as e:
        wlog(f"waiter error: {type(e).__name__}: {e}", p["log"])
        set_state(p, state="error", reason=f"{type(e).__name__}: {e}")
        raise
    finally:
        if not skip_server:
            stop_server()
        set_state(p, state=read_json(p["state"], {}).get("state", "stopped"),
                  reason=read_json(p["state"], {}).get("reason", "exit"))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def cmd_status(root: Path | None = None) -> int:
    p = paths(root)
    pid = 0
    if p["pid"].exists():
        try:
            pid = int(p["pid"].read_text().strip().split()[0])
        except (ValueError, IndexError):
            pid = 0
    print(json.dumps({
        "pid": pid,
        "alive": pid_alive(pid) and this_pid_cmdline(pid) if pid else False,
        "stop_file": p["stop"].exists(),
        "state": read_json(p["state"], {}),
        "queued": pending_calls(p["dir"]),
        "processed": list((read_json(p["processed"], {"calls": {}}) or {}).get("calls") or {}),
        "live_flags": live_flags(),
        "unsafe": unsafe_reason(),
    }, indent=2))
    return 0


def cmd_start(root: Path | None = None) -> int:
    p = paths(root)
    if p["stop"].exists():
        print("QWEN_SHADOW_STOP present; not starting")
        return 1
    if p["pid"].exists():
        try:
            pid = int(p["pid"].read_text().strip().split()[0])
        except (ValueError, IndexError):
            pid = 0
        if pid and pid_alive(pid) and this_pid_cmdline(pid):
            print("already running", pid)
            return 0
    env = os.environ.copy()
    if root is not None:
        env["QWEN_SHADOW_DIR"] = str(root)
    cmd = ["nice", "-n", "19", sys.executable, "-B", str(Path(__file__).resolve()), "run"]
    proc = subprocess.Popen(
        cmd, stdout=open(p["stdout"], "a", encoding="utf-8"),
        stderr=subprocess.STDOUT, start_new_session=True, cwd=str(HERE), env=env,
    )
    # give it a moment to write the pid
    time.sleep(0.6)
    print("started", proc.pid)
    return 0


def cmd_stop(root: Path | None = None) -> int:
    p = paths(root)
    p["stop"].write_text(f"stop requested {now_mst()}\n")
    print("stop file written:", p["stop"])
    return 0


def cmd_dry_run(out: Path, call_id: str, max_turns: int) -> int:
    """End-to-end on a temporary copy: reconstruct, build code packet, mock Qwen,
    log comparison, write a summary. Does not start llama or touch live logs."""
    assert_shadow_only()
    out = Path(out)
    if out.exists() and any(out.iterdir()) and not str(out).startswith(("/tmp", "/workspace/")):
        raise SystemExit(f"refusing to write dry-run into non-temp {out}")
    p = paths(out)
    # Cursor-first so discover does not backfill history, then seed/enqueue the target.
    discover_new_closeouts(p["dir"])
    enqueue_closed_call(call_id, source="dry-run", root=p["dir"])
    # Truncated-JSON fixture check (the failure mode from the 20-turn baseline).
    truncated = (
        '{"order": ["W1", "R2", "P3"], "reasons": [{"id": "W1", "code": "matches_open_ask"},'
        '{"id": "R2", "code": "continuity_from_last_call"}, {"id": "P3", "code": "standing_preference"}],'
        ' "compress": [{"id": "W10", "text": "Typed chat messages reach Iris raw, word for word. On a voice call'
    )
    obj, note = parse_model_json(truncated)
    repair_ok = bool(obj and obj.get("order") == ["W1", "R2", "P3"] and note == "repaired_truncated")
    # Process with the mock caller; skip_server so we never launch llama.
    # Temporarily mark status as skip via skip_server=True.
    rc = waiter_loop(p["dir"], caller=mock_caller_from_sources, max_turns=max_turns,
                     once=True, skip_server=True, confirm_s=0, seeds=())
    summary = read_json(p["summaries"] / f"{call_id}.json", {})
    turns = []
    if p["turns"].exists():
        turns = [json.loads(l) for l in p["turns"].read_text().splitlines() if l.strip()]
    report = {
        "ok": rc == 0 and bool(summary) and bool(turns) and repair_ok and all(t.get("wwa_in_code") for t in turns),
        "rc": rc,
        "repair_ok": repair_ok,
        "repair_note": note,
        "repaired_order": (obj or {}).get("order"),
        "call_id": call_id,
        "n_turns": len(turns),
        "summary": summary,
        "first_turn": {k: turns[0].get(k) for k in (
            "key", "used", "parse", "overlap", "det_ids", "cortex_ids",
            "pick_reasons", "wwa_in_code", "det_tokens", "cortex_tokens",
            "live_flags", "source_notes",
        )} if turns else {},
        "live_flags": live_flags(),
        "unsafe_now": unsafe_reason(),
        "out": str(out),
    }
    write_json(out / "dry_run_report.json", report)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["run", "start", "stop", "status", "enqueue", "dry-run"])
    ap.add_argument("call_id", nargs="?", help="for enqueue / dry-run")
    ap.add_argument("--out", default=None, help="dry-run output directory (temporary copy)")
    ap.add_argument("--call", default=None, help="dry-run call id (default: first seed)")
    ap.add_argument("--max-turns", type=int, default=2, help="dry-run turn cap")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        return cmd_status()
    if a.cmd == "stop":
        return cmd_stop()
    if a.cmd == "start":
        return cmd_start()
    if a.cmd == "enqueue":
        if not a.call_id:
            print("enqueue requires CALL_ID")
            return 2
        print(json.dumps(enqueue_closed_call(a.call_id, source="cli"), indent=2))
        return 0
    if a.cmd == "dry-run":
        out = Path(a.out or f"/tmp/qwen-closeout-dry-{time.strftime('%Y%m%d-%H%M%S')}")
        return cmd_dry_run(out, a.call or a.call_id or SEED_CALLS[0], a.max_turns)
    # run (foreground, used by start)
    if paths()["stop"].exists():
        print("QWEN_SHADOW_STOP present; not running")
        return 1
    lk = open(paths()["lock"], "w", encoding="utf-8")
    try:
        fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another waiter holds the lock")
        return 1
    return waiter_loop()


if __name__ == "__main__":
    raise SystemExit(main())
