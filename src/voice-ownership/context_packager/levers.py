"""Briefing-packet levers: independent, named controls over what Iris's packet holds.

Pure functions over text; reads files only through load_sources() (read-only).
Lever values come from config/voice_ownership.json -> "packet_levers".
Trim rules: identity and where_we_are keep the head (and whole lines); pinned,
epicenter keep the newest lines; recent_verbatim keeps its turns first (newest
turns kept) and fills the rest with tone moments.

Load-time block (added 2026-11-27, Drayden, call 36357d6c): identity_core and GUARDRAILS.md are rendered first,
ahead of every per-turn section. GUARDRAILS.md is verbatim (no lever touches it) and is never trimmed or dropped.
identity_core is never dropped (its richness lever still applies as before). total_cap_tokens counts the whole
packet but only per-turn sections are ever dropped or trimmed to meet it; if the load-time block alone exceeds the cap it is
still kept whole. where_we_are, when included, is always kept in source order (head, up to WHERE_WE_ARE_RESERVED_TOKENS);
other per-turn sections are trimmed first if needed (TRIM_FOR_WWA, never locked slices).

Load-in redesign (2026-11-28 10:20 PM MST, Drayden, live call 77659293): a second lever profile, layout "v2"
(config "packet_levers_v2"; chosen by "packet_profile"; read with active_levers()). v2 per-turn order:
main_thread (MAIN THREAD + OPEN ASKS, hot/main_thread.md), pinned, epicenter (now 10 exchanges; the old
recent_turns section is folded into it), recent_raw (newest raw lines of the last closed calls, hot/recent_raw.md;
the flexible filler that takes whatever the cap leaves), main_thread_end (the MAIN THREAD + Next lines again, at the
bottom). where_we_are, recent_turns, present_shape and rolling_summary are not in v2 (files stay on disk).
baseline() still returns the legacy "packet_levers" so the Qwen cortex and its close-out shadow keep comparing
against the same code packet they started with.
"""
from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

from . import (PackagedContext, Piece, est_tokens, FORMATTERS, GuardrailsMissing, GUARDRAILS_REL, guardrails_raw,
               sha256_text)

ROOT = Path("/workspace/iris")
CONFIG = ROOT / "config" / "voice_ownership.json"
FILES = {
    "identity_core": "ai-memory/IDENTITY_CORE.md",
    "guardrails": GUARDRAILS_REL,
    "pinned": "ai-memory/hot/pinned.md",
    "epicenter": "ai-memory/hot/epicenter.md",
    "recent_turns": "ai-memory/hot/recent_verbatim.md",
    "where_we_are": "ai-memory/hot/where_we_are.md",
    "present_shape": "ai-memory/hot/present_shape.md",
    "rolling_summary": "ai-memory/hot/rolling_summary.md",
    "main_thread": "ai-memory/hot/main_thread.md",          # v2 (2026-11-28 load-in redesign)
    "recent_raw": "ai-memory/hot/recent_raw.md",            # v2
    "live_tail": "ai-memory/hot/live_tail.md",              # v2, 2026-12-01: never a file; the shadow watcher fills it (live_context.py)
}
LOAD_TIME = ["identity_core", "guardrails"]
PER_TURN = ["pinned", "epicenter", "recent_turns", "where_we_are", "present_shape", "rolling_summary"]
ORDER = LOAD_TIME + PER_TURN
ROLE = {"identity_core": "system", "guardrails": "system", "pinned": "system"}
# v2 layout (load-in redesign, 2026-11-28): per-turn order and the trim order when the cap is tight
PER_TURN_V2 = ["main_thread", "pinned", "epicenter", "live_tail", "recent_raw", "main_thread_end"]
ORDER_V2 = LOAD_TIME + PER_TURN_V2
TRIM_V2 = ("recent_raw", "pinned", "epicenter", "main_thread_end", "live_tail", "main_thread")
_HDR = ("#", "[")        # header lines kept when a live section is trimmed (file headers start with #, built ones with [)
IDENTITY_MODES = ("full", "condensed", "minimal")
CUT = "[...trimmed...]"

# Always include this many tokens of where_we_are (source-order head) under the
# 8,000 total cap. 1,400 held every still-valid labeled line on the 2026-11-28
# baseline. The section lever cap may be higher; this is the reserved amount.
WHERE_WE_ARE_RESERVED_TOKENS = 1400

# When reserved where_we_are would overflow the total cap, shrink these per-turn
# sections first (never locked load-time slices). pinned is the largest flexible
# slice (newest lines kept). epicenter and recent_turns stay whole if possible.
TRIM_FOR_WWA = ("rolling_summary", "present_shape", "pinned")

MONITOR_PATH = ROOT / "jobs/voice-ownership/logs/where_we_are_monitor.jsonl"
ALERTS_LOG = ROOT / "alerts/alerts.log"


def baseline() -> dict:
    """Legacy lever set (config "packet_levers"). The Qwen cortex/close-out shadow compare against this."""
    return copy.deepcopy(json.loads(CONFIG.read_text())["packet_levers"])


def active_levers() -> dict:
    """The lever set the per-turn shadow packet uses: config "packet_profile" ("v2" -> "packet_levers_v2",
    anything else -> legacy baseline())."""
    c = json.loads(CONFIG.read_text())
    if c.get("packet_profile") == "v2" and c.get("packet_levers_v2"):
        return _apply_active_rules(copy.deepcopy(c["packet_levers_v2"]))
    return copy.deepcopy(c["packet_levers"])


def _apply_active_rules(lev: dict) -> dict:
    """Overlay the v2 caps adopted between calls (live_cortex/adjustments/active_rules.json, allowlisted and
    bounds-checked at read time; Drayden, live call 77659293, 2026-11-28 10:54 PM MST). Any error -> config values.
    total_cap_tokens is never overridden here (Drayden set 8,000)."""
    try:
        import importlib.util as _u
        f = os.environ.get("IRIS_ACTIVE_RULES_MODULE") or str(Path(__file__).resolve().parent.parent
                                                              / "live_cortex" / "active_rules.py")
        sp = _u.spec_from_file_location("iris_active_rules_lv", f)
        m = _u.module_from_spec(sp); sp.loader.exec_module(m)
        out = lev
        for k, v in m.overrides("levers_v2.").items():
            if k == "total_cap_tokens":
                continue
            try:
                out = set_lever(out, k, v)
            except (KeyError, TypeError):
                continue
        return out
    except Exception:
        return lev


def _is_v2(levers: dict) -> bool:
    return (levers or {}).get("layout") == "v2"


def set_lever(levers: dict, path: str, value) -> dict:
    """Return a copy of levers with dotted `path` set (e.g. 'pinned_notes.cap_tokens')."""
    out = copy.deepcopy(levers)
    d = out
    keys = path.split(".")
    for k in keys[:-1]:
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(path)
    d[keys[-1]] = value
    return out


def validate(levers: dict) -> None:
    if levers["identity_core_richness"]["mode"] not in IDENTITY_MODES:
        raise ValueError("identity mode must be one of %s" % (IDENTITY_MODES,))
    if levers["recent_words_tokens"] is not None and levers["recent_words_tokens"] < 0:
        raise ValueError("recent_words_tokens must be >= 0")


def load_sources(root: Path = ROOT) -> dict[str, str]:
    out = {}
    for k, rel in FILES.items():
        p = Path(root) / rel
        if k == "guardrails":      # verbatim: no strip, so its hash equals the file's hash
            out[k] = p.read_text(encoding="utf-8") if p.is_file() else ""
            continue
        out[k] = p.read_text(errors="replace").strip() if p.is_file() else ""
    return out


# ---- trims (all return text) ----
def _head_lines(text: str, cap_tok: int | None) -> str:
    if cap_tok is None or est_tokens(text) <= cap_tok:
        return text
    keep, used = [], 0
    for ln in text.splitlines():
        t = est_tokens(ln + "\n")
        if used + t > cap_tok:
            break
        keep.append(ln); used += t
    return "\n".join(keep) + "\n" + CUT


def _tail_lines(text: str, cap_tok: int | None, header_prefix: str = "#") -> str:
    if cap_tok is None or est_tokens(text) <= cap_tok:
        return text
    lines = text.splitlines()
    head = [l for l in lines[:6] if l.startswith(header_prefix)]
    body = [l for l in lines if l not in head and l.strip()]
    used = sum(est_tokens(l + "\n") for l in head)
    keep = []
    for ln in reversed(body):
        t = est_tokens(ln + "\n")
        if used + t > cap_tok:
            break
        keep.append(ln); used += t
    return "\n".join(head + [CUT] + list(reversed(keep)))


def identity_text(text: str, mode: str, cap_tok: int | None) -> str:
    """full = whole file; condensed = everything except the Roadmap section;
    minimal = opening block (name, purpose) + Layer 1 + Layer 1a only."""
    secs = re.split(r"(?m)^(?=## )", text)
    pre, rest = secs[0], secs[1:]
    if mode == "condensed":
        keep = [s for s in rest if not s.startswith("## Roadmap")]
        out = pre + "".join(keep)
    elif mode == "minimal":
        keep = [s for s in rest if s.startswith(("## Layer 1:", "## Layer 1a"))]
        out = pre + "".join(keep)
    else:
        out = text
    return _head_lines(out.strip(), cap_tok)


def recent_text(text: str, cap_tok: int | None) -> str:
    """Turns section first (newest turns kept), then tone moments with what remains."""
    if cap_tok is None or est_tokens(text) <= cap_tok:
        return text
    if cap_tok <= 0:
        return ""
    parts = re.split(r"(?m)^(?=## )", text)
    pre, secs = parts[0], parts[1:]
    turns = next((s for s in secs if s.startswith("## Last")), "")
    others = [s for s in secs if s is not turns]
    header = pre.strip().splitlines()[:1]
    used = sum(est_tokens(l + "\n") for l in header)
    out = list(header)
    tl = turns.strip().splitlines()
    if tl:
        t_head, t_body = tl[0], tl[1:]
        out.append(t_head); used += est_tokens(t_head + "\n")
        keep = []
        for ln in reversed(t_body):
            t = est_tokens(ln + "\n")
            if used + t > cap_tok:
                break
            keep.append(ln); used += t
        out += list(reversed(keep))
        if len(keep) < len(t_body):
            out.append(CUT)
    for s in others:
        sl = s.strip().splitlines()
        for i, ln in enumerate(sl):
            t = est_tokens(ln + "\n")
            if used + t > cap_tok:
                out.append(CUT); break
            out.append(ln); used += t
    return "\n".join(out)


def load_time_artifacts(levers: dict, sources: dict[str, str]) -> list[Piece]:
    """Load-time block: identity_core (richness lever as before; never dropped) then GUARDRAILS.md verbatim
    (no lever applies; never trimmed or dropped). Raises GuardrailsMissing if the guardrails text is empty."""
    idc = levers["identity_core_richness"]
    g = sources.get("guardrails", "")
    if not g.strip():
        raise GuardrailsMissing("guardrails text is missing or empty; refusing to build a packet without it")
    it = identity_text(sources["identity_core"], idc["mode"], idc.get("cap_tokens"))
    out = []
    if it.strip():
        out.append(Piece("identity_core", it, 0, "system", est_tokens(it), load_time=True,
                         truncated=CUT in it or len(it) < len(sources["identity_core"]) - 5))
    out.append(Piece("guardrails", g, 1, "system", est_tokens(g), truncated=False, load_time=True))
    return out


def _src_or_disk(sources: dict, key: str) -> str:
    """v2 sources may be missing from an older loader (e.g. a running process with the old briefing_builder):
    fall back to reading the file (read-only)."""
    t = sources.get(key) or ""
    if not t.strip() and key in FILES:
        p = ROOT / FILES[key]
        t = p.read_text(errors="replace").strip() if p.is_file() else ""
        sources[key] = t
    return t


def main_thread_end_text(main_text: str) -> str:
    keep = [l for l in (main_text or "").splitlines() if l.startswith(("Main thread:", "Next:"))]
    m = re.search(r"last carried (\d{4}-\d\d-\d\d \d{1,2}:\d\d [AP]M MST)", main_text or "")     # 2026-12-01: never read as current
    tag = f"carried forward from the last close-out, last carried {m.group(1)}; NOT current" if m else "carried-forward state; NOT current"
    return (f">>> MAIN THREAD (repeat; {tag})\n" + "\n".join(keep)) if keep else ""


def per_turn_sections_v2(levers: dict, sources: dict[str, str]) -> list[Piece]:
    ex = levers["active_turn_extras"]
    texts: dict[str, str] = {}
    mt = _src_or_disk(sources, "main_thread")
    if ex.get("main_thread", {}).get("include", True) and mt.strip():
        texts["main_thread"] = _head_lines(mt, ex.get("main_thread", {}).get("cap_tokens"))
    if levers["pinned_notes"]["include"]:
        texts["pinned"] = _tail_lines(sources.get("pinned", ""), levers["pinned_notes"]["cap_tokens"])
    if ex["epicenter"]["include"]:
        texts["epicenter"] = _tail_lines(sources.get("epicenter", ""), ex["epicenter"]["cap_tokens"])
    lt = sources.get("live_tail") or ""      # 2026-12-01: built by shadow_watcher from raw speech (live_context.py); never read from disk
    if ex.get("live_tail", {}).get("include", False) and lt.strip():
        texts["live_tail"] = _tail_lines(lt, ex["live_tail"].get("cap_tokens"), header_prefix=_HDR)
    rr = _src_or_disk(sources, "recent_raw")
    if ex.get("recent_raw", {}).get("include", True) and rr.strip():
        texts["recent_raw"] = _tail_lines(rr, ex.get("recent_raw", {}).get("cap_tokens"), header_prefix=_HDR)
    if ex.get("main_thread", {}).get("include", True) and mt.strip():
        sources["main_thread_end"] = main_thread_end_text(mt)
        texts["main_thread_end"] = sources["main_thread_end"]
    pieces = []
    for name in PER_TURN_V2:
        t = texts.get(name, "")
        if t.strip():
            pieces.append(Piece(name, t, ORDER_V2.index(name), ROLE.get(name, "context"), est_tokens(t),
                                truncated=CUT in t or len(t) < len(sources.get(name, t)) - 5))
    return pieces


def _fit_v2(lt: list[Piece], per: list[Piece], cap: int, sources: dict) -> tuple[list[Piece], dict]:
    """v2: shrink in TRIM_V2 order (recent_raw is the filler, newest lines kept); locked load-time never touched."""
    report = {"trimmed_to_fit": [], "dropped_for_cap": []}
    room = max(0, cap - sum(p.tokens for p in lt))
    per = list(per)
    for name in TRIM_V2:
        over = sum(p.tokens for p in per) - room
        if over <= 0:
            break
        idx = next((i for i, p in enumerate(per) if p.name == name), None)
        if idx is None:
            continue
        piece = per[idx]
        target = piece.tokens - over
        new = None
        c = target
        while c >= 20:
            new = _retrim_piece(piece, c, sources)
            if new.tokens <= target:
                break
            c -= max(1, new.tokens - target)
            new = None
        if new is None or not new.text.strip():
            report["dropped_for_cap"].append(name)
            per.pop(idx)
        else:
            per[idx] = new
            report["trimmed_to_fit"].append({"name": name, "tokens_before": piece.tokens, "tokens_after": new.tokens})
    return per, report


def per_turn_sections(levers: dict, sources: dict[str, str]) -> list[Piece]:
    if _is_v2(levers):
        return per_turn_sections_v2(levers, sources)
    ex = levers["active_turn_extras"]
    texts: dict[str, str] = {}
    if levers["pinned_notes"]["include"]:
        texts["pinned"] = _tail_lines(sources["pinned"], levers["pinned_notes"]["cap_tokens"])
    if ex["epicenter"]["include"]:
        texts["epicenter"] = _tail_lines(sources["epicenter"], ex["epicenter"]["cap_tokens"])
    rw = levers["recent_words_tokens"]
    if rw is None or rw > 0:
        texts["recent_turns"] = recent_text(sources["recent_turns"], rw)
    if ex["where_we_are"]["include"]:
        texts["where_we_are"] = _head_lines(sources["where_we_are"], ex["where_we_are"]["cap_tokens"])
    if ex["present_shape"]["include"]:
        texts["present_shape"] = _head_lines(sources["present_shape"], ex["present_shape"]["cap_tokens"])
    rs = levers["rolling_summary"]
    if rs["include"]:
        texts["rolling_summary"] = _head_lines(sources["rolling_summary"], rs["cap_tokens"])
    pieces = []
    for name in PER_TURN:
        t = texts.get(name, "")
        if t.strip():
            pieces.append(Piece(name, t, ORDER.index(name), ROLE.get(name, "context"), est_tokens(t),
                                truncated=CUT in t or len(t) < len(sources[name]) - 5))
    return pieces

def _retrim_piece(piece: Piece, cap_tok: int, sources: dict) -> Piece:
    """Re-apply the section's trim rule (head for where_we_are, tail for pinned/epicenter,
    newest-turns-first for recent) down to cap_tok. cap_tok <= 0 yields an empty piece."""
    raw = sources.get(piece.name, piece.text)
    if cap_tok is None or cap_tok <= 0:
        text = ""
    elif piece.name == "recent_turns":
        text = recent_text(raw, cap_tok)
    elif piece.name in ("live_tail", "recent_raw"):
        text = _tail_lines(raw, cap_tok, header_prefix=_HDR)
    elif piece.name in ("pinned", "epicenter"):
        text = _tail_lines(raw, cap_tok)
    else:
        text = _head_lines(raw, cap_tok)
    tok = est_tokens(text) if text.strip() else 0
    return Piece(piece.name, text, piece.priority, piece.role, tok,
                 truncated=bool(text.strip()) and (CUT in text or len(text) < len(raw) - 5),
                 load_time=piece.load_time)


def _fit_total_cap(lt: list[Piece], per: list[Piece], cap: int, sources: dict) -> tuple[list[Piece], dict]:
    """Always include where_we_are in source order (head, up to WHERE_WE_ARE_RESERVED_TOKENS)
    when that section was built. Locked load-time slices are never trimmed or dropped.
    If the packet would exceed cap, trim TRIM_FOR_WWA items first (then any remaining
    lowest-priority per-turn sections). Head-trim where_we_are only if it still does
    not fit; drop it only when remaining room is 0."""
    report = {"trimmed_to_fit": [], "dropped_for_cap": []}
    room = max(0, cap - sum(p.tokens for p in lt))
    wwa = next((p for p in per if p.name == "where_we_are"), None)
    others = [p for p in per if p.name != "where_we_are"]

    reserved = 0
    if wwa:
        want = min(wwa.tokens, WHERE_WE_ARE_RESERVED_TOKENS, room)
        if want <= 0:
            report["dropped_for_cap"].append("where_we_are")
            wwa = None
        elif want < wwa.tokens:
            before = wwa.tokens
            wwa = _retrim_piece(wwa, want, sources)
            reserved = wwa.tokens
            report["trimmed_to_fit"].append(
                {"name": "where_we_are", "tokens_before": before, "tokens_after": reserved, "reason": "reserved_head"})
        else:
            reserved = wwa.tokens

    other_room = max(0, room - reserved)

    def others_sum() -> int:
        return sum(p.tokens for p in others)

    def shrink_named(name: str) -> bool:
        idx = next((i for i, p in enumerate(others) if p.name == name), None)
        if idx is None or others_sum() <= other_room:
            return False
        piece = others[idx]
        new_cap = piece.tokens - (others_sum() - other_room)
        if new_cap < 20:
            report["dropped_for_cap"].append(name)
            others.pop(idx)
            return True
        # 2026-11-28 (call f509a432): a trim rule can overshoot its cap (pinned/epicenter always keep their
        # header lines). The old code then retried the same cap forever and grew the report until the shadow
        # watcher ran out of memory. Step the cap down by the overshoot; drop the section once under 20.
        c, new = new_cap, None
        while c >= 20:
            new = _retrim_piece(piece, c, sources)
            if new.tokens <= new_cap:
                break
            c -= max(1, new.tokens - new_cap)
            new = None
        if new is None:
            report["dropped_for_cap"].append(name)
            others.pop(idx)
            return True
        others[idx] = new
        report["trimmed_to_fit"].append(
            {"name": name, "tokens_before": piece.tokens, "tokens_after": others[idx].tokens})
        return True

    for name in TRIM_FOR_WWA:
        while others_sum() > other_room and any(p.name == name for p in others):
            if not shrink_named(name):
                break

    while others and others_sum() > other_room:
        last = others[-1]
        new_cap = last.tokens - (others_sum() - other_room)
        if new_cap < 20:
            report["dropped_for_cap"].append(last.name)
            others.pop()
            continue
        others[-1] = _retrim_piece(last, new_cap, sources)
        report["trimmed_to_fit"].append(
            {"name": last.name, "tokens_before": last.tokens, "tokens_after": others[-1].tokens})
        break

    if wwa and reserved + others_sum() > room:
        want = room - others_sum()
        if want < 20:
            report["dropped_for_cap"].append("where_we_are")
            wwa = None
        elif want < wwa.tokens:
            before = wwa.tokens
            wwa = _retrim_piece(wwa, want, sources)
            report["trimmed_to_fit"].append(
                {"name": "where_we_are", "tokens_before": before, "tokens_after": wwa.tokens})

    by_name = {p.name: p for p in others}
    if wwa and wwa.text.strip():
        by_name["where_we_are"] = wwa
    fitted = [by_name[n] for n in PER_TURN if n in by_name and by_name[n].text.strip()]
    return fitted, report


def apply_levers(levers: dict, sources: dict[str, str], report: dict | None = None) -> list[Piece]:
    """Load-time block first, then per-turn sections. total_cap_tokens is enforced
    without dropping or trimming locked load-time slices. When where_we_are is
    included, it is always kept (source-order head, up to WHERE_WE_ARE_RESERVED_TOKENS)
    and lower-flex per-turn items are trimmed first if the cap requires it. If
    where_we_are is not in the packet, lowest-priority per-turn sections are still
    dropped whole until the packet fits (previous behaviour)."""
    validate(levers)
    lt = load_time_artifacts(levers, sources)
    per = per_turn_sections(levers, sources)
    cap = levers.get("total_cap_tokens")
    cap_report = {"trimmed_to_fit": [], "dropped_for_cap": []}
    if cap:
        if _is_v2(levers):
            per, cap_report = _fit_v2(lt, per, cap, sources)
        elif any(p.name == "where_we_are" for p in per):
            per, cap_report = _fit_total_cap(lt, per, cap, sources)
        else:
            room = max(0, cap - sum(p.tokens for p in lt))
            while per and sum(p.tokens for p in per) > room:
                cap_report["dropped_for_cap"].append(per[-1].name)
                per.pop()
    if report is not None:
        report.clear()
        report.update(cap_report)
    return lt + per


def _in_unittest() -> bool:
    import sys
    return "unittest" in sys.modules


def _call_status() -> dict:
    try:
        return json.loads((ROOT / "alerts" / "status.json").read_text())
    except Exception:
        return {}


def record_wwa_monitor(pkg: PackagedContext, cap_report: dict, cap: int | None,
                       monitor_path: Path | None = None, alerts_path: Path | None = None) -> dict:
    """Size-only log for the real (non-shadow) build_packet path. The shadow pipeline
    writes its own monitor flags to logs/shadow_pipeline/shadow_turns.jsonl and
    should call build_packet(..., monitor=False). If where_we_are is missing, the
    packet is over cap, or other items were trimmed to fit, also append a FLAG
    line to alerts.log. Never writes packet text."""
    import os
    from datetime import datetime
    from zoneinfo import ZoneInfo

    wwa = next((p for p in pkg.pieces if p.name == "where_we_are"), None)
    trimmed_other = [t for t in (cap_report or {}).get("trimmed_to_fit", []) if t.get("name") != "where_we_are"]
    dropped_other = [n for n in (cap_report or {}).get("dropped_for_cap", []) if n != "where_we_are"]
    included = wwa is not None and bool(wwa.text.strip())
    over = bool(cap) and pkg.est_tokens > cap
    flags = []
    if not included:
        flags.append("missing")
    if over:
        flags.append("over_cap")
    if trimmed_other or dropped_other:
        flags.append("trimmed_other")
    rec = {
        "at": datetime.now(ZoneInfo("America/Phoenix")).strftime("%Y-%m-%d %H:%M:%S MST"),
        "where_we_are_included": included,
        "where_we_are_tokens": wwa.tokens if wwa else 0,
        "where_we_are_truncated": bool(wwa and wwa.truncated),
        "packet_tokens": pkg.est_tokens,
        "cap": cap,
        "under_cap": (pkg.est_tokens <= cap) if cap else True,
        "trimmed_to_fit": list((cap_report or {}).get("trimmed_to_fit", [])),
        "dropped_for_cap": list((cap_report or {}).get("dropped_for_cap", [])),
        "dropped": list(pkg.dropped),
        "flags": flags,
        "user_tokens": est_tokens(pkg.user_text),
    }
    path = Path(monitor_path or os.environ.get("IRIS_WWA_MONITOR_PATH") or MONITOR_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    if flags:
        alert = Path(alerts_path or os.environ.get("IRIS_WWA_ALERTS_PATH") or ALERTS_LOG)
        line = {"at": rec["at"], "event": "FLAG", "id": "where_we_are_monitor",
                "reason": "where_we_are packet: " + ", ".join(flags),
                "where_we_are_included": included, "packet_tokens": rec["packet_tokens"],
                "cap": cap, "flags": flags,
                "trimmed_to_fit": rec["trimmed_to_fit"], "dropped_for_cap": rec["dropped_for_cap"]}
        with alert.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    return rec


def build_packet(user_text: str, levers: dict | None = None, sources: dict | None = None,
                 fmt: str = "chat_window", monitor: bool | None = None) -> PackagedContext:
    """Assemble the deterministic packet. monitor=False skips the standalone jsonl
    (used by the shadow pipeline, which logs to shadow_turns.jsonl instead).
    monitor=True always records. monitor=None records only on a live call and
    not under unittest."""
    import os
    levers = levers or baseline()
    sources = sources if sources is not None else load_sources()
    cap_report: dict = {}
    pieces = apply_levers(levers, sources, report=cap_report)
    total = est_tokens(user_text) + sum(p.tokens for p in pieces)
    dropped = [n for n in (ORDER_V2 if _is_v2(levers) else ORDER) if n not in [p.name for p in pieces]]
    gp = next(p for p in pieces if p.name == "guardrails")
    cap = levers.get("total_cap_tokens")
    meta = {"levers": levers, "guardrails_sha256": sha256_text(gp.text),
            "load_time_tokens": sum(p.tokens for p in pieces if p.load_time),
            "per_turn_tokens": sum(p.tokens for p in pieces if not p.load_time),
            "cap_report": cap_report}
    pkg = PackagedContext(fmt, FORMATTERS[fmt](pieces, user_text), pieces, dropped, total, user_text, meta)
    if monitor is None:
        force = os.environ.get("IRIS_WWA_MONITOR")
        if force == "0":
            monitor = False
        elif force == "1":
            monitor = True
        else:
            monitor = bool(_call_status().get("call_live")) and not _in_unittest()
    if monitor:
        try:
            meta["wwa_monitor"] = record_wwa_monitor(pkg, cap_report, cap)
        except Exception:
            pass   # monitoring must never fail a packet build
    return pkg
