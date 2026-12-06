"""Perception split: the switch and the echo detector (standard library only; never raises).

Key:   perception_split.enabled   (true = split on, the default; false = old path)
File:  /workspace/iris/config/perception_split.json
Env:   PERCEPTION_SPLIT_ENABLED=1|0|true|false|on|off   (wins over the file)
       PERCEPTION_SPLIT_CONFIG=<path>                    (use another file)
Lookup order: env value, env path, the master file, then a sibling perception_split.json
next to this module (for a copy that runs on another machine). Nothing found or unreadable
-> enabled. Read fresh on every call, so a flip takes effect without a restart.

Echo detector: a mic-side ("You") line is an echo suspect when it has at least MIN_WORDS words
and at least RATIO of its words occur in the agent's speech within WINDOW_S seconds. This is the
same measure used in the 2026-11-18 context-regression rerun (raw_echo.py). It never edits a log;
it only says which lines look like the agent's own voice heard back by the microphone.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

KEY = "perception_split.enabled"
ENV_VALUE = "PERCEPTION_SPLIT_ENABLED"
ENV_PATH = "PERCEPTION_SPLIT_CONFIG"
def _iris_project_root():
    """Project root from paths.py (2026-11-24, code review Stage 2). Returns None when this copy
    runs outside the project or paths.py cannot be loaded; the line below then falls back to this
    module's own folder or config search, so a copied module keeps working."""
    try:
        import importlib.util as _ilu, pathlib as _pl
        for _d in _pl.Path(__file__).resolve().parents:
            if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir():
                _s = _ilu.spec_from_file_location("iris_paths", _d / "paths.py")
                _m = _ilu.module_from_spec(_s)
                _s.loader.exec_module(_m)
                return _pl.Path(_m.PROJECT_ROOT)
    except Exception:  # noqa: BLE001
        pass
    return None


PROJECT_ROOT = _iris_project_root()
MASTER_PATH = (PROJECT_ROOT / "config" / "perception_split.json") if PROJECT_ROOT else Path(__file__).resolve().parent / "perception_split.json"  # outside the project: the sibling file
FILE_NAME = "perception_split.json"

WINDOW_S, RATIO, MIN_WORDS = 40.0, 0.8, 3
MIC_SPEAKERS = ("You",)
AGENT_SPEAKERS = ("Bot", "Them")

_TRUE = {"1", "true", "yes", "on", "enabled"}
_FALSE = {"0", "false", "no", "off", "disabled"}
STAMP_RE = r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M"
LOG_LINE = re.compile(rf"^({STAMP_RE})(?: \w+)?\s+(You|Bot|Them|System):\s?(.*)$")
_WORDS = re.compile(r"[a-z0-9']+")


def _parse(value):
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    return True if s in _TRUE else False if s in _FALSE else None


def _candidates():
    p = os.environ.get(ENV_PATH)
    if p:
        yield Path(p)
    yield MASTER_PATH
    yield Path(__file__).resolve().parent / FILE_NAME


def config_path():
    for p in _candidates():
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def enabled() -> bool:
    """True = split on (context path does not ingest perception data)."""
    try:
        v = _parse(os.environ.get(ENV_VALUE, ""))
        if v is not None:
            return v
        p = config_path()
        if p is None:
            return True
        data = json.loads(p.read_text(encoding="utf-8"))
        v = _parse((data.get("perception_split") or {}).get("enabled", True))
        return True if v is None else v
    except Exception:  # noqa: BLE001 - never raise into a caller
        return True


def words(text):
    return _WORDS.findall((text or "").lower())


def parse_stamp(s):
    try:
        return datetime.strptime(s.strip(), "%Y-%m-%d %I:%M:%S %p")
    except (ValueError, AttributeError):
        return None


def is_echo(text, t, agent_lines, window_s=WINDOW_S, ratio=RATIO, min_words=MIN_WORDS):
    """agent_lines: iterable of (datetime, text). Returns (flag, best_ratio)."""
    w = words(text)
    if len(w) < min_words or t is None:
        return False, 0.0
    near = set()
    for at, txt in agent_lines:
        if at is not None and abs((at - t).total_seconds()) <= window_s:
            near.update(words(txt))
    if not near:
        return False, 0.0
    r = sum(1 for k in w if k in near) / len(w)
    return r >= ratio, round(r, 3)


def parse_log_lines(text):
    """[(lineno, datetime, speaker, text, raw_line)] for speaker lines of a capture log."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        m = LOG_LINE.match(line.strip())
        if m:
            out.append((i, parse_stamp(m.group(1)), m.group(2), m.group(3), line))
    return out


def echo_lines(text, extra_agent=()):
    """Line numbers of mic-side lines in a capture log that look like the agent's own voice.
    extra_agent: more (datetime, text) agent lines, e.g. from the app's call record."""
    rows = parse_log_lines(text)
    agent = [(t, x) for _, t, s, x, _ in rows if s in AGENT_SPEAKERS] + list(extra_agent)
    found = {}
    for i, t, s, x, _ in rows:
        if s in MIC_SPEAKERS:
            flag, r = is_echo(x, t, agent)
            if flag:
                found[i] = r
    return found
