#!/usr/bin/env python3
"""Ingest a mid-call PC snapshot that is already on the box.

Does not run archive_stage.py and does not touch the PC or transcripts/raw.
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
    ap.add_argument("path")
    ap.add_argument("--config", default=str(JOB_DIR / "config.json"))
    args = ap.parse_args(argv)
    cfg = icb.load_config(Path(args.config))
    buf = icb.CallBuffer(args.call_id, cfg)
    r = icb.ingest_pc_partial(buf, Path(args.path))
    print(json.dumps(r.__dict__, indent=2, default=str))
    return 0 if r.status == "accepted" else 1


if __name__ == "__main__":
    raise SystemExit(main())
