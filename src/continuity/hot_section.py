#!/usr/bin/env python3
"""HOT_START pieces for the continuity layer (called by hot_tables.py build).

flag_line()  -> the close-of-call line placed near the top (cap 400 bytes, close_flag.LINE_CAP)
section()    -> '## CONTINUITY' pointer lines (cap SECTION_CAP bytes; refuses larger)
Pointers only: the data stays in its own files, so HOT_START does not grow with it.
"""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuity_common as cc
import close_flag

SECTION_CAP = 900
TOOLS = f"{PROJECT_ROOT}/jobs/continuity"


def flag_line():
    return close_flag.render_line()


def section():
    lines = ["## CONTINUITY (pointers; open the file before answering from it)"]
    if cc.GOALS.exists():
        t = cc.GOALS.read_text(encoding="utf-8")
        n = len(re.findall(r"^- ", t, re.M))
        state = "DRAFT, unconfirmed" if "DRAFT" in t.split("\n## ")[0] else "confirmed"
        lines.append(f"- standing goals (Drayden's; {n} items, {state}): AM:hot/standing_goals.md")
    if cc.TOPICS.exists():
        c = json.loads(cc.TOPICS.read_text(encoding="utf-8")).get("count", 0)
        lines.append(f"- topics index ({c} topics, what has been covered): python3 {TOOLS}/topics_index.py find <words>")
    if cc.WEIGHTS.exists():
        c = len(json.loads(cc.WEIGHTS.read_text(encoding="utf-8")).get("entries", []))
        lines.append(f"- memory weights ({c}; distance x importance): AM:hot/memory_focus.md; Drayden bumps: {TOOLS}/memory_weight.py bump <id> <0-1>")
    if cc.REACH.exists():
        lines.append("- reach notes (to raise this call): AM:hot/reach_notes.md")
    if len(lines) == 1:
        return []
    text = "\n".join(lines)
    if len(text.encode()) > SECTION_CAP:
        raise cc.Refused(f"REFUSED: CONTINUITY section is {len(text.encode())} bytes (> {SECTION_CAP}).")
    return lines
