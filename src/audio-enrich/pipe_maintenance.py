#!/usr/bin/env python3
"""Audio pipe maintenance system: config loader, timing overlay, and consistency audit.

Created 2026-11-27, about 5:15 PM MST (America/Phoenix), at Drayden's direction on voice call 7af6abd8.
Read-only. It does not start, stop or edit anything. It never touches the live receiver or recognizer.

Single config: /workspace/iris/config/audio_pipe_maintenance.json
Doc:           /workspace/iris/ai-memory/topics/Audio_Pipe_Maintenance_System.md

  python3 pipe_maintenance.py status   one-line status plus the component table
  python3 pipe_maintenance.py audit    check config against code; exit 1 on any problem
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PATH = Path("/workspace/iris/config/audio_pipe_maintenance.json")

# maintenance timing key -> watchdog cfg key
TIMING_TO_WATCHDOG = {
    "pc_start_seconds": "restart_after_seconds",
    "red_seconds": "grace_seconds",
    "start_resend_min_interval_seconds": "control_min_interval_seconds",
}


def load_maintenance(path=None):
    p = Path(path or os.environ.get("IRIS_PIPE_MAINT_CONFIG") or DEFAULT_PATH)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def timing_overlay(maint):
    """Watchdog cfg overrides taken from the maintenance config (only valid positive numbers)."""
    out = {}
    t = (maint or {}).get("timing") or {}
    for mk, wk in TIMING_TO_WATCHDOG.items():
        v = t.get(mk)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            out[wk] = float(v)
    return out


def _read(rel, root=HERE):
    try:
        return (Path(root) / rel).read_text(encoding="utf-8")
    except OSError:
        return ""


def audit(maint, root=HERE):
    """Return a list of problem strings; empty means consistent."""
    problems = []
    if not isinstance(maint, dict):
        return ["maintenance config missing or unreadable"]
    t = maint.get("timing") or {}

    # 1. every recovery action has exactly one owner, and that owner is a known component or 'manual'
    comp_ids = {c.get("id") for c in maint.get("components") or []}
    for name, act in (maint.get("recovery_actions") or {}).items():
        owner = act.get("owner")
        if not owner or not isinstance(owner, str):
            problems.append(f"action {name}: no single owner")
            continue
        if owner not in comp_ids and not owner.startswith("manual"):
            problems.append(f"action {name}: owner {owner!r} is not a component")
        if owner in (act.get("not_owned_by") or []):
            problems.append(f"action {name}: owner also listed in not_owned_by")
    # components must have owner and role
    for c in maint.get("components") or []:
        if not c.get("owner") or not c.get("role"):
            problems.append(f"component {c.get('id')}: owner and role are required")

    # 2. diagnostics: every tap labeled TEMPORARY with a flag and the sunset note
    d = maint.get("diagnostics") or {}
    sunset = "remove after migration off the PC pipe"
    taps = {k: v for k, v in d.items() if isinstance(v, dict)}
    if not taps:
        problems.append("diagnostics section has no taps")
    for k, v in taps.items():
        if v.get("label") != "TEMPORARY":
            problems.append(f"diagnostic {k}: not labeled TEMPORARY")
        if not isinstance(v.get("enabled"), bool):
            problems.append(f"diagnostic {k}: enabled flag must be true or false")
        if v.get("sunset_note") != sunset:
            problems.append(f"diagnostic {k}: sunset note must be {sunset!r}")

    # 3. code agrees with config (only checks files that exist under root)
    rx = _read("audio_receiver.py", root)
    if rx:
        pi, pt = t.get("keepalive_ping_interval_seconds"), t.get("keepalive_ping_timeout_seconds")
        if f"ping_interval={pi}, ping_timeout={pt}" not in rx:
            problems.append(f"audio_receiver.py keepalive does not match config ({pi}/{pt})")
        reset = t.get("reconnect_reset_seconds")
        if not re.search(rf"\bback = {float(reset)}\b", rx):
            problems.append(f"audio_receiver.py reconnect reset is not {reset}")
        mx = t.get("reconnect_backoff_max_seconds")
        if f"back = min({float(mx)}, back * 2)" not in rx:
            problems.append(f"audio_receiver.py backoff max is not {mx}")
    dr = _read("pc/doors.py", root)
    if dr:
        pi, pt = t.get("keepalive_ping_interval_seconds"), t.get("keepalive_ping_timeout_seconds")
        if f"ping_interval={pi}, ping_timeout={pt}" not in dr:
            problems.append(f"pc/doors.py keepalive does not match config ({pi}/{pt})")
    # the PC start must come before RED
    ps, rs = t.get("pc_start_seconds"), t.get("red_seconds")
    if not (isinstance(ps, (int, float)) and isinstance(rs, (int, float)) and 0 < ps < rs):
        problems.append("pc_start_seconds must be positive and less than red_seconds")
    return problems


def status_line(maint, problems=None):
    t = (maint or {}).get("timing") or {}
    taps = [k for k, v in ((maint or {}).get("diagnostics") or {}).items() if isinstance(v, dict)]
    acts = len((maint or {}).get("recovery_actions") or {})
    p = audit(maint) if problems is None else problems
    return (
        f"Unified audio-pipe maintenance: {acts} recovery actions, one owner each; "
        f"reconnect reset {t.get('reconnect_reset_seconds')} s, keepalive {t.get('keepalive_ping_interval_seconds')}/"
        f"{t.get('keepalive_ping_timeout_seconds')} s, PC start {t.get('pc_start_seconds')} s, RED {t.get('red_seconds')} s; "
        f"{len(taps)} TEMPORARY diagnostic taps; audit {'clean' if not p else str(len(p)) + ' problem(s)'}"
    )


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "status"
    maint = load_maintenance()
    if maint is None:
        print("maintenance config missing or unreadable:", DEFAULT_PATH)
        return 1
    problems = audit(maint)
    if cmd == "audit":
        for p in problems:
            print("PROBLEM:", p)
        print(status_line(maint, problems))
        return 1 if problems else 0
    print(status_line(maint, problems))
    for c in maint.get("components") or []:
        print(f"  {c['id']:<12} owner={c['owner']} | {c.get('state', '')}")
    for name, a in (maint.get("recovery_actions") or {}).items():
        print(f"  action {name:<34} -> {a['owner']}")
    for k, v in (maint.get("diagnostics") or {}).items():
        if isinstance(v, dict):
            print(f"  TEMPORARY tap {k}: enabled={v.get('enabled')}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
