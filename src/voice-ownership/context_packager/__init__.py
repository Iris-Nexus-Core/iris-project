"""Iris-curated context packaging (Phase A).

Iris chooses what the backend sees: pieces from her own memory files, ordered
by priority, trimmed to a token budget, then rendered by a swappable formatter
(chat-window plain text or API messages JSON). Read-only on memory files.
"""
from __future__ import annotations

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


@dataclass
class PackagedContext:
    format: str
    payload: object          # str for chat_window, list[dict] for api
    pieces: list[Piece]
    dropped: list[str]
    est_tokens: int
    user_text: str
    meta: dict = field(default_factory=dict)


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


def build(user_text: str, *, root: Path = ROOT, token_budget: int = 3000,
          chars_per_token: int = 4, fmt: str = "chat_window", sources=None,
          extra: list[tuple] | None = None) -> PackagedContext:
    """Assemble a package. extra: (name, text, priority, role, share) pieces Iris adds herself."""
    cands = collect(root, sources) + list(extra or [])
    cands.sort(key=lambda c: c[2])
    user_tok = est_tokens(user_text, chars_per_token)
    remaining = max(0, token_budget - user_tok)
    pieces, dropped = [], []
    for name, txt, prio, role, share in cands:
        cap = min(remaining, max(1, int(token_budget * share)))
        if cap < 20:
            dropped.append(name)
            continue
        keep = "tail" if name in ("recent_turns", "epicenter") else "head"
        t, cut = _trim(txt, cap, chars_per_token, keep)
        tok = est_tokens(t, chars_per_token)
        pieces.append(Piece(name, t, prio, role, tok, cut))
        remaining -= tok
    total = user_tok + sum(p.tokens for p in pieces)
    formatter = FORMATTERS[fmt]
    return PackagedContext(fmt, formatter(pieces, user_text), pieces, dropped, total, user_text,
                           {"budget": token_budget})


def to_chat_window(pieces: list[Piece], user_text: str) -> str:
    """Plain text for pasting into the Grok Bot chat window."""
    parts = ["[Iris context - curated by Iris; use it, do not repeat it]"]
    for p in pieces:
        parts.append(f"--- {p.name} ---\n{p.text}")
    parts.append(f"--- message ---\n{user_text}")
    return "\n\n".join(parts)


def to_api_messages(pieces: list[Piece], user_text: str) -> list[dict]:
    """OpenAI-compatible messages list for a direct xAI API call."""
    sys_parts = [f"## {p.name}\n{p.text}" for p in pieces if p.role == "system"]
    ctx_parts = [f"## {p.name}\n{p.text}" for p in pieces if p.role != "system"]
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
            "pieces": [{"name": p.name, "tokens": p.tokens, "truncated": p.truncated} for p in pkg.pieces]}


if __name__ == "__main__":
    import sys
    fmt = sys.argv[1] if len(sys.argv) > 1 else "chat_window"
    print(json.dumps(summary(build("smoke test", fmt=fmt)), indent=1))
