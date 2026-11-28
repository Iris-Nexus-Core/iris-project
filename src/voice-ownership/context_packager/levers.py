"""Briefing-packet levers: independent, named controls over what Iris's packet holds.

Pure functions over text; reads files only through load_sources() (read-only).
Lever values come from config/voice_ownership.json -> "packet_levers".
Trim rules: identity and where_we_are keep the head (and whole lines); pinned,
epicenter keep the newest lines; recent_verbatim keeps its turns first (newest
turns kept) and fills the rest with tone moments.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from . import PackagedContext, Piece, est_tokens, FORMATTERS

ROOT = Path("/workspace/iris")
CONFIG = ROOT / "config" / "voice_ownership.json"
FILES = {
    "identity_core": "ai-memory/IDENTITY_CORE.md",
    "pinned": "ai-memory/hot/pinned.md",
    "epicenter": "ai-memory/hot/epicenter.md",
    "recent_turns": "ai-memory/hot/recent_verbatim.md",
    "where_we_are": "ai-memory/hot/where_we_are.md",
    "present_shape": "ai-memory/hot/present_shape.md",
    "rolling_summary": "ai-memory/hot/rolling_summary.md",
}
ORDER = ["identity_core", "pinned", "epicenter", "recent_turns", "where_we_are", "present_shape", "rolling_summary"]
ROLE = {"identity_core": "system", "pinned": "system"}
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


def apply_levers(levers: dict, sources: dict[str, str]) -> list[Piece]:
    validate(levers)
    ex = levers["active_turn_extras"]
    idc = levers["identity_core_richness"]
    texts: dict[str, str] = {}
    texts["identity_core"] = identity_text(sources["identity_core"], idc["mode"], idc.get("cap_tokens"))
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
    for prio, name in enumerate(ORDER):
        t = texts.get(name, "")
        if t.strip():
            pieces.append(Piece(name, t, prio, ROLE.get(name, "context"), est_tokens(t),
                                truncated=CUT in t or len(t) < len(sources[name]) - 5))
    cap = levers.get("total_cap_tokens")
    if cap:   # lowest-priority pieces dropped whole until it fits (identity_core is never dropped)
        while len(pieces) > 1 and sum(p.tokens for p in pieces) > cap:
            pieces.pop()
    return pieces


def build_packet(user_text: str, levers: dict | None = None, sources: dict | None = None,
                 fmt: str = "chat_window") -> PackagedContext:
    levers = levers or baseline()
    sources = sources if sources is not None else load_sources()
    pieces = apply_levers(levers, sources)
    total = est_tokens(user_text) + sum(p.tokens for p in pieces)
    dropped = [n for n in ORDER if n not in [p.name for p in pieces]]
    return PackagedContext(fmt, FORMATTERS[fmt](pieces, user_text), pieces, dropped, total, user_text,
                           {"levers": levers})
