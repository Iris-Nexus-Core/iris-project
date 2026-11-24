#!/usr/bin/env python3
"""Verify-and-seal a call's close-out buffer.

Does not append SUMMARIES, rebuild HOT_START, write the canonical digest,
run epicenter.py close, or change the standing close-out order. Those
stay in the existing hangup pass.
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("call_id")
    ap.add_argument("--config", default=str(JOB_DIR / "config.json"))
    ap.add_argument("--verify-only", action="store_true")
    args = ap.parse_args(argv)
    cfg = icb.load_config(Path(args.config))
    buf = icb.CallBuffer(args.call_id, cfg)
    if args.verify_only:
        report = buf.verify()
    else:
        report = buf.seal()
    print(json.dumps(report, indent=2, default=str))
    if args.verify_only:
        return 0 if report.get("complete") or report.get("already_sealed") else 1
    return 0 if report.get("sealed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
