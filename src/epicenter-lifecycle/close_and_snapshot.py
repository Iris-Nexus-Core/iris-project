#!/usr/bin/env python3
"""Close-out helper for the epicenter buffer: close only a matching live
buffer, then package snapshot_<call8>.txt so the next call is not pointed
at an older snapshot (today: 40e5bfba).

This script never talks to the PC, never touches IrisCall, and is not
wired into the live voice loop. Close-out runs it explicitly.

Toggle: epicenter_package_snapshot_at_close in
jobs/epicenter-lifecycle/config.json (shipped OFF).

When OFF: print a diagnosis only. No close, no snapshot, no gap file.

When ON and the live buffer is for this call: run epicenter.py close
--call <call8>, then write source_epicenter_<call8>.md (verbatim) and
snapshot_<call8>.txt (mechanical wrapper + verbatim buffer + the fixed
center-point recovery paragraph). No call-specific caution is invented.

When ON and the live buffer is not for this call: do not close, do not
package a snapshot, and write a gap record under gap_dir.

Usage:
  python3 /workspace/iris/jobs/epicenter-lifecycle/close_and_snapshot.py <call8>
  python3 /workspace/iris/jobs/epicenter-lifecycle/close_and_snapshot.py --config PATH <call8>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

JOB = Path("/workspace/iris/jobs/epicenter-lifecycle")
PROJECT = Path("/workspace/iris")
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "core"))  # Stage 7: trunk scripts live in core/

import epicenter as ep  # noqa: E402

TZ = ZoneInfo("America/Phoenix")
DEFAULT_CONFIG = JOB / "config.json"
DEFAULT_SNAPSHOT_DIR = PROJECT / "experiments" / "epicenter-snapshot-injection"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_GAP = 2

HABIT = (
    "--- Habit / conduct (not in epicenter.md; script never writes prose; standard recovery) ---\n"
    "Center-point recovery: read FOCUS for what he was waiting on; restate only the last "
    "full Iris turn with state spoken that was cut off, nothing earlier; if I interrupted "
    "him, go back one turn; resume from open and waiting, not only my last sentence; never "
    "say I lack a line I spoke in the last three exchanges.\n"
)


def now_stamp() -> str:
    return datetime.now(TZ).strftime("%-I:%M:%S %p MST")


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def load_config(path: Path | None = None) -> dict:
    cfg = {
        "epicenter_package_snapshot_at_close": False,
        "snapshot_dir": str(DEFAULT_SNAPSHOT_DIR),
        "gap_dir": str(DEFAULT_SNAPSHOT_DIR / "gaps"),
    }
    p = Path(path) if path else DEFAULT_CONFIG
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            cfg.update(data)
    return cfg


def enabled(cfg: dict) -> bool:
    return bool(cfg.get("epicenter_package_snapshot_at_close"))


def file_sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def buffer_state() -> dict:
    P = ep.paths()
    b = ep.load(P)
    raw = ""
    if P["buf"].is_file():
        raw = P["buf"].read_text(encoding="utf-8")
    return {"parsed": b, "raw": raw, "path": P["buf"]}


def package_snapshot(call8: str, raw: str, snapshot_dir: Path, closed_at: str) -> dict:
    data = raw.encode("utf-8")
    sha = file_sha(data)
    size = len(data)
    source = snapshot_dir / f"source_epicenter_{call8}.md"
    snap = snapshot_dir / f"snapshot_{call8}.txt"
    atomic_write(source, raw if raw.endswith("\n") else raw + "\n")
    header = (
        "===== BEGIN EPICENTER SNAPSHOT (experiment; alongside HOT_START + system prompt; not a replacement) =====\n"
        f"{call8} CLOSED | {size} B | sha256 {sha}\n"
        f"Sealed source {closed_at}. Closed previous-call snapshot for the next call; not the live thread.\n"
        "\n"
        "--- Sequence / readback (verbatim) ---\n"
    )
    body = raw if raw.endswith("\n") else raw + "\n"
    footer = (
        "\n"
        + HABIT
        + "===== END EPICENTER SNAPSHOT =====\n"
    )
    atomic_write(snap, header + body + footer)
    return {
        "source": str(source),
        "snapshot": str(snap),
        "sha256": sha,
        "bytes": size,
    }


def write_gap(gap_dir: Path, call8: str, parsed: dict, reason: str) -> Path:
    path = gap_dir / f"gap-{call8}.txt"
    text = (
        f"# Epicenter close gap\n"
        f"call: {call8}\n"
        f"buffer_call: {parsed.get('call')}\n"
        f"buffer_state: {parsed.get('state')}\n"
        f"at: {now_iso()} ({now_stamp()})\n"
        f"reason: {reason}\n"
        "close was not performed; snapshot was not packaged.\n"
    )
    atomic_write(path, text)
    return path


def run(call8: str, cfg: dict) -> int:
    on = enabled(cfg)
    state = buffer_state()
    parsed = state["parsed"]
    raw = state["raw"]
    match = parsed.get("call") == call8
    lines = [
        f"toggle=epicenter_package_snapshot_at_close",
        f"helper={'on' if on else 'off'}",
        f"call={call8}",
        f"buffer_call={parsed.get('call')}",
        f"buffer_state={parsed.get('state')}",
        f"buffer_path={state['path']}",
        f"match={'yes' if match else 'no'}",
    ]
    if not on:
        lines.append("action=none")
        lines.append("message=The close-and-snapshot helper is off. No close, no snapshot, and no gap file were written. Use epicenter.py close --call <call8> only when the live buffer matches this call; otherwise record the gap by hand.")
        sys.stdout.write("\n".join(lines) + "\n")
        return EXIT_OK

    if not match:
        reason = (
            f"live buffer is for call {parsed.get('call')}, not {call8}; "
            "close was not performed; snapshot was not packaged"
        )
        gap = write_gap(Path(cfg["gap_dir"]), call8, parsed, reason)
        lines.append("action=gap")
        lines.append(f"gap={gap}")
        lines.append(f"reason={reason}")
        sys.stdout.write("\n".join(lines) + "\n")
        return EXIT_GAP

    # Matching buffer: close, then package the closed text.
    rc = ep.main(["close", "--call", call8, "--quiet"])
    if rc not in (0, None):
        lines.append("action=close-failed")
        lines.append(f"close_rc={rc}")
        sys.stdout.write("\n".join(lines) + "\n")
        return EXIT_ERROR
    closed = buffer_state()
    if closed["parsed"].get("state") != "closed" or closed["parsed"].get("call") != call8:
        lines.append("action=close-failed")
        lines.append("reason=buffer did not stamp closed for this call")
        sys.stdout.write("\n".join(lines) + "\n")
        return EXIT_ERROR
    packed = package_snapshot(call8, closed["raw"], Path(cfg["snapshot_dir"]), now_stamp())
    lines.append("action=closed-and-packaged")
    lines.append(f"snapshot={packed['snapshot']}")
    lines.append(f"source={packed['source']}")
    lines.append(f"sha256={packed['sha256']}")
    lines.append(f"bytes={packed['bytes']}")
    sys.stdout.write("\n".join(lines) + "\n")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Close a matching epicenter buffer and package its snapshot.")
    ap.add_argument("--config")
    ap.add_argument("call8")
    args = ap.parse_args(argv)
    try:
        call8 = (args.call8 or "").strip().lower()
        if call8.startswith("call-"):
            call8 = call8[5:]
        call8 = call8.split("-", 1)[0]
        if len(call8) != 8:
            raise SystemExit(f"refused: call id must be 8 hex characters (got {args.call8!r})")
        cfg = load_config(Path(args.config) if args.config else None)
        return run(call8, cfg)
    except SystemExit as e:
        # argparse and our own refusals
        if isinstance(e.code, str):
            sys.stderr.write(e.code + "\n")
            return EXIT_ERROR
        return int(e.code or 0)


if __name__ == "__main__":
    raise SystemExit(main())
