"""Configuration loading with protected-invariant checks.

A variant file may set "_extends" to inherit from another file in the same
directory. Nested dictionaries merge; other values replace.
"""
import copy
import json
from pathlib import Path

from .errors import ProtectedInvariantError

ROOT = Path(__file__).resolve().parent.parent


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if k == "_extends":
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path=None, overrides: dict | None = None) -> dict:
    path = Path(path) if path else ROOT / "config" / "default.json"
    if not path.is_absolute():
        path = ROOT / path
    data = json.loads(path.read_text(encoding="utf-8"))
    if "_extends" in data:
        parent = load_config(path.parent / data["_extends"])
        data = _merge(parent, data)
    if overrides:
        data = _merge(data, overrides)
    check_invariants(data)
    return data


def check_invariants(cfg: dict) -> None:
    """Refuse any configuration that would strip the agent's own prior replies."""
    pw = cfg.get("perceptive_window", {})
    if pw.get("strip_own_replies") or not pw.get("keep_own_replies_full_text", False):
        raise ProtectedInvariantError(
            "Perceptive window invariant: the full text of the agent's own prior "
            "replies must stay in context in every variant."
        )
    au = cfg.get("audio_upload", {})
    if au.get("enabled") and not au.get("consent_given"):
        raise ProtectedInvariantError("Audio upload cannot be enabled without consent_given.")
