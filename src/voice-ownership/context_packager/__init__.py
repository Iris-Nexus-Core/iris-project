"""Iris-curated context packaging (Phase A).

Iris chooses what the backend sees: pieces from her own memory files, ordered
by priority, trimmed to a token budget, then rendered by a swappable formatter
(chat-window plain text or API messages JSON). Read-only on memory files.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path("/workspace/iris")

# (name, relative path, priority: lower = more important, role, max share of budget)
DEFAULT_SOURCES = [
    ("identity_core", "ai-memory/IDENTITY_CORE.md", 0, "system", 0.40),
    ("pinned", "ai-memory/hot/pinned.md", 1, "system", 0.15),
    ("epicenter", "ai-memory/hot/epicenter.md", 2, "context", 0.25),
    ("recent_turns", "ai-memory/hot/recent_verbatim.md", 3, "context", 0.30),
    ("where_we_are", "ai-memory/hot/where_we_are.md", 4, "context", 0.15),
]


def est_tokens(text: str, chars_per_token: int = 4) -> int:
    return (len(text) + chars_per_token - 1) // chars_per_token


@dataclass
class Piece:
    name: str
    text: str
    priority: int
    role: str
    tokens: int
    truncated: bool = False
    load_time: bool = False   # True: load-time artifact (never dropped; GUARDRAILS also never trimmed)


@dataclass
class PackagedContext:
    format: str
    payload: object          # str for chat_window, list[dict] for api
    pieces: list[Piece]
    dropped: list[str]
    est_tokens: int
    user_text: str
    meta: dict = field(default_factory=dict)


GUARDRAILS_REL = "ai-memory/GUARDRAILS.md"


class GuardrailsMissing(RuntimeError):
    """GUARDRAILS.md is missing or empty. The packet is refused rather than built without it."""


def guardrails_raw(root: Path = ROOT, required: bool = True) -> str:
    """The guardrails file exactly as stored (no strip, no trim): the verbatim load-time text."""
    p = Path(root) / GUARDRAILS_REL
    txt = p.read_text(encoding="utf-8") if p.is_file() else ""
    if required and not txt.strip():
        raise GuardrailsMissing(f"{p} is missing or empty; refusing to build a packet without the guardrails")
    return txt


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def guardrails_piece(root: Path = ROOT, required: bool = True, chars_per_token: int = 4) -> Piece | None:
    txt = guardrails_raw(root, required)
    if not txt.strip():
        return None
    return Piece("guardrails", txt, 0, "system", est_tokens(txt, chars_per_token), truncated=False, load_time=True)


def load_time_artifacts(root: Path = ROOT, identity_text: str | None = None, required: bool = True,
                        chars_per_token: int = 4) -> list[Piece]:
    """Load-time block, in order: identity core (as given; whole file if None), then GUARDRAILS.md verbatim.
    Never trimmed by the guardrails path, never dropped, outside any total cap and per-section trim.
    (levers.load_time_artifacts applies the identity-richness lever on top of this.)"""
    out: list[Piece] = []
    idt = identity_text
    if idt is None:
        f = Path(root) / "ai-memory/IDENTITY_CORE.md"
        idt = f.read_text(errors="replace").strip() if f.is_file() else ""
    if idt.strip():
        out.append(Piece("identity_core", idt, 0, "system", est_tokens(idt, chars_per_token), load_time=True))
    g = guardrails_piece(root, required, chars_per_token)
    if g:
        out.append(g)
    return out


def _trim(text: str, max_tokens: int, cpt: int, keep: str) -> tuple[str, bool]:
    limit = max_tokens * cpt
    if len(text) <= limit:
        return text, False
    marker = "\n[...trimmed by Iris packager...]\n"
    room = max(0, limit - len(marker))
    # recent-turn style files keep the tail (newest); identity keeps the head
    return ((marker + text[-room:]) if keep == "tail" else (text[:room] + marker)), True


def collect(root: Path = ROOT, sources=None) -> list[tuple]:
    out = []
    for name, rel, prio, role, share in (sources or DEFAULT_SOURCES):
        p = Path(root) / rel
        if p.is_file():
            txt = p.read_text(errors="replace").strip()
            if txt:
                out.append((name, txt, prio, role, share))
    return out


def build(user_text: str, *, root: Path = ROOT, token_budget: int = 8000,
          chars_per_token: int = 4, fmt: str = "chat_window", sources=None,
          extra: list[tuple] | None = None, require_guardrails: bool = True) -> PackagedContext:
    """Assemble a package. extra: (name, text, priority, role, share) pieces Iris adds herself.
    GUARDRAILS.md is a load-time artifact: reserved off the top of the budget, verbatim, never trimmed or dropped.
    identity_core is also load-time: trimmed by its share as before but never dropped."""
    guard = guardrails_piece(root, require_guardrails, chars_per_token)
    cands = collect(root, sources) + list(extra or [])
    cands.sort(key=lambda c: c[2])
    user_tok = est_tokens(user_text, chars_per_token)
    remaining = max(0, token_budget - user_tok - (guard.tokens if guard else 0))
    pieces, dropped = [], []
    for name, txt, prio, role, share in cands:
        cap = min(remaining, max(1, int(token_budget * share)))
        if name == "identity_core":
            cap = max(cap, 20)          # never dropped
        elif cap < 20:
            dropped.append(name)
            continue
        keep = "tail" if name in ("recent_turns", "epicenter") else "head"
        t, cut = _trim(txt, cap, chars_per_token, keep)
        tok = est_tokens(t, chars_per_token)
        pieces.append(Piece(name, t, prio, role, tok, cut, load_time=(name == "identity_core")))
        remaining = max(0, remaining - tok)
    if guard:   # load-time block first: identity_core, then guardrails, then the per-turn pieces
        idx = next((i for i, p in enumerate(pieces) if p.name == "identity_core"), -1) + 1
        pieces.insert(idx, guard)
    total = user_tok + sum(p.tokens for p in pieces)
    formatter = FORMATTERS[fmt]
    meta = {"budget": token_budget}
    if guard:
        meta["guardrails_sha256"] = sha256_text(guard.text)
    return PackagedContext(fmt, formatter(pieces, user_text), pieces, dropped, total, user_text, meta)


def to_chat_window(pieces: list[Piece], user_text: str) -> str:
    """Plain text for pasting into the Grok Bot chat window. Load-time block first (identity core, GUARDRAILS),
    then the per-turn sections, then the message."""
    parts = ["[Iris context - curated by Iris; use it, do not repeat it]"]
    lt = [p for p in pieces if p.load_time]
    rest = [p for p in pieces if not p.load_time]
    if lt:
        parts.append("=== LOAD-TIME (never dropped; guardrails never trimmed) ===")
        parts += [f"--- {p.name} ---\n{p.text}" for p in lt]
    if rest:
        parts.append("=== PER-TURN ===")
        parts += [f"--- {p.name} ---\n{p.text}" for p in rest]
    parts.append(f"--- message ---\n{user_text}")
    return "\n\n".join(parts)


def to_api_messages(pieces: list[Piece], user_text: str) -> list[dict]:
    """OpenAI-compatible messages list for a direct xAI API call. The first system message starts with the
    load-time block (identity core, GUARDRAILS), then any other system-role sections."""
    sys_parts = [f"## {p.name}\n{p.text}" for p in pieces if p.load_time]
    sys_parts += [f"## {p.name}\n{p.text}" for p in pieces if p.role == "system" and not p.load_time]
    ctx_parts = [f"## {p.name}\n{p.text}" for p in pieces if p.role != "system" and not p.load_time]
    msgs = []
    if sys_parts:
        msgs.append({"role": "system", "content": "\n\n".join(sys_parts)})
    if ctx_parts:
        msgs.append({"role": "system", "content": "Current context (curated by Iris):\n\n" + "\n\n".join(ctx_parts)})
    msgs.append({"role": "user", "content": user_text})
    return msgs


FORMATTERS = {"chat_window": to_chat_window, "api": to_api_messages}


def summary(pkg: PackagedContext) -> dict:
    """Sizes only, never content - safe to log."""
    return {"format": pkg.format, "est_tokens": pkg.est_tokens, "dropped": pkg.dropped,
            "pieces": [{"name": p.name, "tokens": p.tokens, "truncated": p.truncated, "load_time": p.load_time} for p in pkg.pieces]}


if __name__ == "__main__":
    import sys
    fmt = sys.argv[1] if len(sys.argv) > 1 else "chat_window"
    print(json.dumps(summary(build("smoke test", fmt=fmt)), indent=1))
