"""Briefing-packet levers: independent, named controls over what Iris's packet holds.

Pure functions over text; reads files only through load_sources() (read-only).
Lever values come from config/voice_ownership.json -> "packet_levers".
Trim rules: identity and where_we_are keep the head (and whole lines); pinned,
epicenter keep the newest lines; recent_verbatim keeps its turns first (newest
turns kept) and fills the rest with tone moments.

Load-time block (added 2026-11-27, Drayden, call 36357d6c): identity_core and GUARDRAILS.md are rendered first,
ahead of every per-turn section. GUARDRAILS.md is verbatim (no lever touches it) and is never trimmed or dropped.
identity_core is never dropped (its richness lever still applies as before). total_cap_tokens counts the whole
packet but only per-turn sections are ever dropped to meet it; if the load-time block alone exceeds the cap it is
still kept whole.
"""
from __future__ import annotations

import copy
import json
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
}
LOAD_TIME = ["identity_core", "guardrails"]
PER_TURN = ["pinned", "epicenter", "recent_turns", "where_we_are", "present_shape", "rolling_summary"]
ORDER = LOAD_TIME + PER_TURN
ROLE = {"identity_core": "system", "guardrails": "system", "pinned": "system"}
IDENTITY_MODES = ("full", "condensed", "minimal")
CUT = "[...trimmed...]"


def baseline() -> dict:
    return copy.deepcopy(json.loads(CONFIG.read_text())["packet_levers"])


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


def per_turn_sections(levers: dict, sources: dict[str, str]) -> list[Piece]:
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


def apply_levers(levers: dict, sources: dict[str, str]) -> list[Piece]:
    """Load-time block first, then per-turn sections. total_cap_tokens drops lowest-priority per-turn sections
    whole until the packet fits; the load-time block is never dropped or trimmed to meet it."""
    validate(levers)
    lt = load_time_artifacts(levers, sources)
    per = per_turn_sections(levers, sources)
    cap = levers.get("total_cap_tokens")
    if cap:
        room = max(0, cap - sum(p.tokens for p in lt))
        while per and sum(p.tokens for p in per) > room:
            per.pop()
    return lt + per


def build_packet(user_text: str, levers: dict | None = None, sources: dict | None = None,
                 fmt: str = "chat_window") -> PackagedContext:
    levers = levers or baseline()
    sources = sources if sources is not None else load_sources()
    pieces = apply_levers(levers, sources)
    total = est_tokens(user_text) + sum(p.tokens for p in pieces)
    dropped = [n for n in ORDER if n not in [p.name for p in pieces]]
    gp = next(p for p in pieces if p.name == "guardrails")
    meta = {"levers": levers, "guardrails_sha256": sha256_text(gp.text),
            "load_time_tokens": sum(p.tokens for p in pieces if p.load_time),
            "per_turn_tokens": sum(p.tokens for p in pieces if not p.load_time)}
    return PackagedContext(fmt, FORMATTERS[fmt](pieces, user_text), pieces, dropped, total, user_text, meta)
