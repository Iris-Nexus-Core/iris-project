"""Iris voice call shortcut (PC). Thin wrapper (2026-12-01): everything is done by callctl.py, the one start/stop
controller (same folder). Run via iris_box_call.cmd:

  iris_box_call.cmd          start: ordered start of the PC half and the box half, each step verified ready; prints READY
                             or the first step that failed (then everything is stopped again).
  iris_box_call.cmd stop     one-command stop of both sides (durable if the box is paused). Also: status.
Log: callctl.log beside this file. Previous version: iris_box_call.py.bak-2026-12-01."""
import sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import callctl  # noqa: E402

arg = sys.argv[1:2]
rc = callctl.main(["stop"] if arg == ["stop"] else ["status"] if arg == ["status"] else ["start"])
if rc:
    time.sleep(25)                       # keep the window open so the error can be read
sys.exit(rc)
