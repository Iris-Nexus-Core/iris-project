"""Master on/off switch for the anti-interruption scaffold (one key, one file).

Key:   anti_interruption_scaffold.enabled   (true = scaffold runs, false = scaffold bypassed)
File:  /workspace/iris/config/anti_interruption_scaffold.json
Env:   ANTI_INTERRUPTION_SCAFFOLD_ENABLED=1|0|true|false|on|off   (wins over the file)
       ANTI_INTERRUPTION_SCAFFOLD_CONFIG=<path>                    (use another file)

Lookup order: env value, env path, the master file, then the nearest
config/anti_interruption_scaffold.json in a folder above this module, then a
sibling anti_interruption_scaffold.json next to this module (for copies that
run on another machine). Nothing found or unreadable -> enabled (the default).
The value is read fresh on every call, so a flip takes effect without a restart.

The never-talk-over-the-user core and the cut-off restate rule are NOT behind
this switch; they stay on regardless. Standard library only; never raises.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

KEY = "anti_interruption_scaffold.enabled"
ENV_VALUE = "ANTI_INTERRUPTION_SCAFFOLD_ENABLED"
ENV_PATH = "ANTI_INTERRUPTION_SCAFFOLD_CONFIG"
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
MASTER_PATH = (PROJECT_ROOT / "config" / "anti_interruption_scaffold.json") if PROJECT_ROOT else None  # None: config/ folder search below
FILE_NAME = "anti_interruption_scaffold.json"
DISABLED_MESSAGE = "anti-interruption scaffold disabled (anti_interruption_scaffold.enabled = false)"

_TRUE = {"1", "true", "yes", "on", "enabled"}
_FALSE = {"0", "false", "no", "off", "disabled"}


def _parse(value):
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    return None


def _candidates():
    env_path = os.environ.get(ENV_PATH)
    if env_path:
        yield Path(env_path)
    if MASTER_PATH is not None:
        yield MASTER_PATH
    here = Path(__file__).resolve().parent
    for parent in here.parents:
        yield parent / "config" / FILE_NAME
    yield here / FILE_NAME


def config_path():
    """The file that decides the value, or None when no file is found."""
    for p in _candidates():
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def status():
    """(enabled, source) where source names what decided the value."""
    env = os.environ.get(ENV_VALUE)
    if env is not None:
        parsed = _parse(env)
        if parsed is not None:
            return parsed, f"env {ENV_VALUE}={env.strip()}"
    p = config_path()
    if p is None:
        return True, "default (no config file found)"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        block = data.get("anti_interruption_scaffold", {}) if isinstance(data, dict) else {}
        parsed = _parse(block.get("enabled", True)) if isinstance(block, dict) else None
        if parsed is None:
            return True, f"default (unrecognised value in {p})"
        return parsed, str(p)
    except Exception as e:  # noqa: BLE001 - a broken file must never break a caller
        return True, f"default ({p} unreadable: {type(e).__name__})"


def enabled() -> bool:
    return status()[0]
