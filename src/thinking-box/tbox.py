#!/usr/bin/env python3
"""Short command for the thinking box: tbox.py solo [status|on|off|now [SECONDS]] | bpm | bpm 66 | bpm +10 | bpm -10 | budget | budget calls N | budget tokens N | budget breaker MIN | budget breaker reset | status | start | stop | freeze | thaw | ping."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import thinking_box  # noqa: E402
sys.exit(thinking_box.main(sys.argv))
