#!/usr/bin/env python3
"""One briefing builder for Iris (Drayden, call f509a432, 2026-11-28 3:55 PM MST).

HOT_START (live call-start briefing) and the context packager (shadow-test briefing packet) used to be two
parallel assemblers over overlapping files. They are now one builder with a mode switch:

  fast  live calls: emits HOT_START exactly as core/hot_tables.py build always has
        (close flag, START HERE, present shape, where_we_are head + kept sections, core identity pointers,
        continuity, rules/prefs/paths, call-start server/tool rows, context map; <= 13,000 B / 13,800 rendered).
  full  shadow test: emits the context packager's packet
        (load-time IDENTITY_CORE + GUARDRAILS verbatim, then the per-turn sections of the active lever profile;
        8,000-token cap). Since 2026-11-28 10:20 PM MST (load-in redesign, call 77659293) the active profile is v2:
        main_thread, pinned, epicenter (10 exchanges), recent_raw, main_thread_end. Legacy: pinned, epicenter,
        recent_turns, where_we_are, present_shape, rolling_summary under packet_levers.

Same core logic: one source registry and one loader (load_sources) feed both modes, so where_we_are.md and
present_shape.md are read once, the same way, for either shape. Only the emitted shape differs; the shape
renderers stay where they were (fast: hot_tables.render/compose; full: context_packager.levers.build_packet),
so the close-out recap edit (LAST_CALL_RECAP in core/hot_tables.py) and the levers config are untouched.

Old entry points still work as thin wrappers: `hot_tables.py build` composes through compose_hot_start() here,
and shadow_watcher.build_shadow_packet() calls build("full"). Read-only on memory files; writes nothing except
HOT_START via `write` (same path rules as hot_tables.py build, incl. $HOT_TABLES_OUT staging).

CLI:
  briefing_builder.py fast [--print]          compose HOT_START (no write) and print sizes (or the text)
  briefing_builder.py write                   same as: hot_tables.py build
  briefing_builder.py full "<turn text>" [--fmt chat_window|api] [--print]
"""
from __future__ import annotations

import importlib.util as _ilu
import pathlib as _pl
import sys
from pathlib import Path

_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = Path(_PM.PROJECT_ROOT)

MODES = ("fast", "full")
# One registry: key -> path relative to ai-memory/hot (hot=True) or to the project root. Union of both shapes' files.
SOURCES = {
    "identity_core": ("ai-memory/IDENTITY_CORE.md", False),
    "guardrails": ("ai-memory/GUARDRAILS.md", False),
    "pinned": ("pinned.md", True),
    "epicenter": ("epicenter.md", True),
    "recent_turns": ("recent_verbatim.md", True),
    "where_we_are": ("where_we_are.md", True),
    "present_shape": ("present_shape.md", True),
    "rolling_summary": ("rolling_summary.md", True),
    "main_thread": ("main_thread.md", True),     # v2 packet (load-in redesign, 2026-11-28 10:20 PM MST, call 77659293)
    "recent_raw": ("recent_raw.md", True),       # v2 packet
}
FAST_KEYS = ("where_we_are", "present_shape")   # files the fast shape reads as text (tables stay in hot_tables)
VERBATIM = ("guardrails",)                       # never stripped, so its hash equals the file's hash


def source_paths(root: Path | None = None, hot_dir: Path | None = None) -> dict[str, Path]:
    root = Path(root or PROJECT_ROOT)
    hot = Path(hot_dir) if hot_dir else root / "ai-memory" / "hot"
    return {k: (hot / rel if is_hot else root / rel) for k, (rel, is_hot) in SOURCES.items()}


def load_sources(root: Path | None = None, hot_dir: Path | None = None, keys=None) -> dict[str, str]:
    """The one loader. Whole file, stripped (guardrails verbatim); missing file -> ''."""
    out = {}
    for k, p in source_paths(root, hot_dir).items():
        if keys is not None and k not in keys:
            continue
        if k in VERBATIM:
            out[k] = p.read_text(encoding="utf-8") if p.is_file() else ""
        else:
            out[k] = p.read_text(encoding="utf-8", errors="replace").strip() if p.is_file() else ""
    return out


def _hot_tables():
    if "hot_tables" in sys.modules:
        return sys.modules["hot_tables"]
    f = Path(__file__).resolve().parent / "hot_tables.py"
    s = _ilu.spec_from_file_location("hot_tables", f); m = _ilu.module_from_spec(s)
    sys.modules["hot_tables"] = m
    s.loader.exec_module(m)
    return m


def _levers():
    vo = PROJECT_ROOT / "jobs" / "voice-ownership"
    if str(vo) not in sys.path:
        sys.path.insert(0, str(vo))
    from context_packager import levers as LV  # noqa: E402
    return LV


def compose_hot_start(ht=None, sources: dict | None = None, record_overflow=None):
    """Fast mode -> (HOT_START text, collapse steps). ht: the hot_tables module to render with (its HOT dir and
    constants; tests repoint ht.HOT). Sources are loaded from that HOT dir by the one loader."""
    ht = ht or _hot_tables()
    if sources is None:
        sources = load_sources(hot_dir=ht.HOT, keys=FAST_KEYS)
    return ht.compose(sources=sources, record_overflow=record_overflow)


def build(mode: str, user_text: str = "", *, sources: dict | None = None, levers: dict | None = None,
          fmt: str = "chat_window", monitor=None, ht=None, record_overflow=None):
    """mode='fast' -> HOT_START text (str). mode='full' -> PackagedContext (the packager packet)."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
    if mode == "fast":
        return compose_hot_start(ht, sources, record_overflow)[0]
    lv = _levers()
    if levers is None and hasattr(lv, "active_levers"):   # v2 profile when config packet_profile says so (2026-11-28)
        levers = lv.active_levers()
    if sources is None:
        sources = load_sources()
    src = {k: sources.get(k, "") for k in lv.FILES}
    return lv.build_packet(user_text, levers=levers, sources=src, fmt=fmt, monitor=monitor)


def main(a):
    if not a or a[0] in ("-h", "--help"):
        print(__doc__); return 0
    cmd, show = a[0], "--print" in a
    if cmd == "fast":
        ht = _hot_tables()
        text, col = compose_hot_start(ht, record_overflow=False)
        sys.stdout.write(text if show else f"fast: {len(text.encode())} B; {ht.fmt_bytes(text)} rendered; collapsed: {', '.join(col) or '-'}\n")
        return 0
    if cmd == "write":
        _hot_tables().build(); return 0
    if cmd == "full":
        args = [x for x in a[1:] if x != "--print"]
        fmt = "chat_window"
        if "--fmt" in args:
            i = args.index("--fmt"); fmt = args[i + 1]; del args[i:i + 2]
        pkt = build("full", " ".join(args) or "smoke test", fmt=fmt, monitor=False)
        if show:
            print(pkt.payload if isinstance(pkt.payload, str) else pkt.payload)
        else:
            print(f"full: {pkt.est_tokens} est tokens; pieces: {', '.join(p.name for p in pkt.pieces)}; dropped: {pkt.dropped}")
        return 0
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
