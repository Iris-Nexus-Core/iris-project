#!/usr/bin/env python3
"""Toggle for the cognitive-architecture module (config/cognitive_arch.json). Shipped OFF.

A finding is active only when the master 'enabled' AND its own flag are true.
Env override for the master switch: COGNITIVE_ARCH_ENABLED=1|0.
Missing or unreadable config means OFF (fail closed), unlike the scaffold toggle.
Config path override for tests: COGNITIVE_ARCH_CONFIG.
Built 2026-11-24 (Drayden's approval, voice call 8d6121ae, about 10:00 PM MST).
"""
import json
import os
from pathlib import Path

FINDINGS = ("base_level_activation", "spreading_activation", "prediction_error")
_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = _ROOT / "config" / "cognitive_arch.json"


def config_path():
    p = os.environ.get("COGNITIVE_ARCH_CONFIG", "").strip()
    return Path(p) if p else DEFAULT_CONFIG


def _block():
    try:
        d = json.loads(config_path().read_text(encoding="utf-8"))
        b = d.get("cognitive_arch", {})
        return b if isinstance(b, dict) else {}
    except (OSError, ValueError):
        return {}


def master_enabled():
    env = os.environ.get("COGNITIVE_ARCH_ENABLED", "").strip()
    if env in ("0", "1"):
        return env == "1"
    return _block().get("enabled") is True


def finding_enabled(name):
    if name not in FINDINGS:
        raise ValueError(f"unknown finding {name!r}; expected one of {FINDINGS}")
    return master_enabled() and _block().get(name) is True


def status():
    return {"config": str(config_path()), "enabled": master_enabled(),
            **{f: finding_enabled(f) for f in FINDINGS}}


if __name__ == "__main__":
    print(json.dumps(status(), indent=1))
