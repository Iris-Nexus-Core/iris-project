#!/usr/bin/env python3
"""Mid-call PC-snapshot due helper (box-side only).

This helper never talks to the PC, never calls ListMachines, never runs
archive_stage.py, never touches IrisCall, and never kills or restarts capture.

It reads pc_snapshot_due.json for the current open call, tells the parent
whether a snapshot is due, and acknowledges the flag only after a successful
ingest already on the box.

Parent steps when the helper is ON and a snapshot is due. Run them off the
spoken voice-turn path (at call start, from a mid-call sidecar, or at a
between-turn seam — never as part of a spoken turn):

  python3 /workspace/iris/jobs/closeout-buffer/snapshot_due_helper.py check [--call <call8>]

  If the exit code is 2 (due):
    1. ListMachines; select <PC_HOSTNAME> only.
    2. On that machine only, run only archive_stage.py (read-only on logs).
       Do not restart capture. Do not touch IrisCall. Install nothing. No autostart.
    3. CopyToBox the resulting stage.zip onto this box.
    4. python3 /workspace/iris/jobs/closeout-buffer/snapshot_due_helper.py ingest <call8> <path-to-zip>

Toggle: snapshot_due_helper_enabled in jobs/closeout-buffer/config.json.
Shipped OFF. When OFF, check reports the flag but exits 0 and does not ask
the parent to act; ingest through this helper is refused so the live path
stays unchanged. The low-level ingest_pc_partial.py command is unchanged.

This helper does not depend on the anti-interruption scaffold.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

JOB_DIR = Path("/workspace/iris/jobs/closeout-buffer")
if str(JOB_DIR) not in sys.path:
    sys.path.insert(0, str(JOB_DIR))

import icb_lib as icb  # noqa: E402

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DUE = 2


PARENT_STEPS = """parent_steps:
  1. ListMachines; select {machine} only.
  2. On that machine only, run only archive_stage.py (read-only on logs). Do not restart capture. Do not touch IrisCall. Install nothing. No autostart.
  3. CopyToBox the resulting stage.zip onto this box.
  4. python3 /workspace/iris/jobs/closeout-buffer/snapshot_due_helper.py ingest {call8} <path-to-zip-on-the-box>"""


def helper_enabled(cfg: dict) -> bool:
    return bool(cfg.get("snapshot_due_helper_enabled"))


def resolve_call(cfg: dict, raw: str | None) -> str | None:
    if raw:
        return icb.normalize_call_id(raw)
    cur = icb.current_call_file(cfg)
    if cur.is_file():
        text = cur.read_text(encoding="utf-8").strip()
        if text:
            try:
                return icb.normalize_call_id(text)
            except Exception:
                return None
    return None


def due_path(cfg: dict, call8: str) -> Path:
    root = Path(cfg.get("buffer_root") or icb.DEFAULT_BUFFER_ROOT)
    return icb.call_dirs(root, call8)["pc_due"]


def read_due(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def is_due(doc: dict | None, call8: str) -> bool:
    if not doc:
        return False
    if doc.get("due") is not True:
        return False
    got = (doc.get("call_id") or "").strip().lower()
    return (not got) or got == call8


def emit(lines: list[str]) -> None:
    sys.stdout.write("\n".join(lines) + "\n")


def cmd_check(cfg: dict, raw_call: str | None) -> int:
    enabled = helper_enabled(cfg)
    call8 = resolve_call(cfg, raw_call)
    machine = cfg.get("machine_name") or "<PC_HOSTNAME>"
    lines = [
        f"helper={'on' if enabled else 'off'}",
        f"toggle=snapshot_due_helper_enabled",
        f"call={call8 or 'none'}",
        f"act=no",
        f"due=false",
    ]
    if not call8:
        lines.append("reason=no current call; pass --call or write run/current_call")
        if not enabled:
            lines.append("message=The snapshot due helper is off. Do not run PC steps from this helper until the toggle is enabled.")
        emit(lines)
        return EXIT_OK
    path = due_path(cfg, call8)
    doc = read_due(path)
    due = is_due(doc, call8)
    lines[2] = f"call={call8}"
    lines[4] = f"due={'true' if due else 'false'}"
    lines.append(f"flag={path}")
    if doc and doc.get("written_at"):
        lines.append(f"written_at={doc.get('written_at')}")
    if doc and "acknowledged_at" in doc:
        lines.append(f"acknowledged_at={doc.get('acknowledged_at')}")
    if not enabled:
        lines.append("message=The snapshot due helper is off. Do not run PC steps from this helper until the toggle is enabled.")
        if due:
            lines.append("note=A due flag is present, but the helper will not ask the parent to act while the toggle is off.")
        emit(lines)
        return EXIT_OK
    if not due:
        lines.append("reason=no due flag for this call")
        emit(lines)
        return EXIT_OK
    lines[3] = "act=yes"
    lines.append(PARENT_STEPS.format(machine=machine, call8=call8))
    emit(lines)
    return EXIT_DUE


def acknowledge(path: Path, call8: str, result: icb.OfferResult, src: Path) -> dict:
    prev = read_due(path) or {}
    rec = dict(prev)
    rec["call_id"] = call8
    rec["due"] = False
    rec["acknowledged_at"] = icb.now_iso()
    rec["acknowledged_by"] = "snapshot_due_helper"
    rec["ingest_status"] = result.status
    rec["ingest_source"] = str(src)
    rec["ingest_seq"] = result.seq
    rec["ingest_path"] = result.path
    extra = result.extra or {}
    rec["ingest_sha256"] = extra.get("sha256") or extra.get("partial_sha256")
    path.parent.mkdir(parents=True, exist_ok=True)
    icb.atomic_write_json(path, rec) if hasattr(icb, "atomic_write_json") else _atomic_json(path, rec)
    return rec


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def cmd_ingest(cfg: dict, raw_call: str, zip_path: str) -> int:
    enabled = helper_enabled(cfg)
    call8 = icb.normalize_call_id(raw_call)
    src = Path(zip_path)
    if not enabled:
        emit([
            "helper=off",
            "toggle=snapshot_due_helper_enabled",
            f"call={call8}",
            "ack=no",
            "message=The snapshot due helper is off. Ingest through this helper is refused. Use ingest_pc_partial.py if you need the unchanged path, or enable the toggle first.",
        ])
        return EXIT_ERROR
    if not src.is_file():
        emit([
            "helper=on",
            f"call={call8}",
            "ack=no",
            f"error=zip not found: {src}",
        ])
        return EXIT_ERROR
    flag = due_path(cfg, call8)
    doc = read_due(flag)
    if doc and doc.get("call_id") and doc.get("call_id") != call8:
        emit([
            "helper=on",
            f"call={call8}",
            "ack=no",
            f"error=due flag is for call {doc.get('call_id')}, not {call8}",
        ])
        return EXIT_ERROR
    buf = icb.CallBuffer(call8, cfg)
    result = icb.ingest_pc_partial(buf, src, note="ingested by snapshot_due_helper; ack only after accept")
    if result.status != "accepted":
        emit([
            "helper=on",
            f"call={call8}",
            "ack=no",
            f"ingest_status={result.status}",
            f"reason={result.reason}",
        ])
        return EXIT_ERROR
    # Pull sha from the stored snapshot if the offer result did not carry it.
    sha = None
    stored = list(buf.d["pc_snapshots"].glob("*"))
    if stored:
        newest = max(stored, key=lambda p: p.stat().st_mtime)
        sha = icb.sha256_bytes(newest.read_bytes())
        result.extra = dict(result.extra or {})
        result.extra.setdefault("sha256", sha)
    rec = acknowledge(flag, call8, result, src)
    emit([
        "helper=on",
        f"call={call8}",
        "ack=yes",
        f"ingest_status={result.status}",
        f"ingest_path={result.path}",
        f"acknowledged_at={rec['acknowledged_at']}",
        f"due=false",
    ])
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mid-call PC-snapshot due helper (box-side only).")
    ap.add_argument("--config", default=str(JOB_DIR / "config.json"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_c = sub.add_parser("check", help="report whether a mid-call snapshot is due")
    p_c.add_argument("--call", dest="call8")
    sub.add_parser("status", help="alias of check")
    p_i = sub.add_parser("ingest", help="ingest a zip already on the box and ack the flag")
    p_i.add_argument("call8")
    p_i.add_argument("path")
    args = ap.parse_args(argv)
    cfg = icb.load_config(Path(args.config))
    if args.cmd in ("check", "status"):
        return cmd_check(cfg, getattr(args, "call8", None))
    if args.cmd == "ingest":
        return cmd_ingest(cfg, args.call8, args.path)
    return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
