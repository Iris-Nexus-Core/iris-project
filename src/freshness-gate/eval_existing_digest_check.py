#!/usr/bin/env python3
"""Read-only probe of the EXISTING archive_call.py digest_check() against temp fixtures.

Imports archive_call (no edits) and calls digest_check(path, rows) with fabricated manifest rows,
so the real MANIFEST and digest are never read or touched. Prints exit code and output per case.
"""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import contextlib, io, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # do not refresh archive_call's .pyc cache
sys.path.insert(0, str(PROJECT_ROOT)); sys.path.insert(0, str(PROJECT_ROOT / "core"))  # Stage 7: trunk scripts live in core/
import archive_call as ac  # noqa: E402

HDR = "# Near-Field Summary Map v1 - digest\n# Built: {b}\n# Current call log: {c}, 10 turns\n" + "x" * 3000 + "\n"
ROWS = [{"name": "call-2026-11-17-05.txt", "kind": "final", "call_end": "2026-11-17 5:46:46 AM MST"}]


def probe(label, text, rows=ROWS):
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "d.txt"
        if text is not None:
            p.write_text(text)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = ac.digest_check(str(p), rows)
    last = buf.getvalue().strip().splitlines()[-1]
    print(f"{label:<58} exit {code}  | {last}")


probe("missing digest", None)
probe("fresh (names newest, built after end)", HDR.format(b="2026-11-17 5:52:13 AM", c="call-2026-11-17-05.txt"))
probe("older than newest secured log", HDR.format(b="2026-11-17 3:25:00 AM", c="call-2026-11-17-04.txt"))
probe("built before the named call ended", HDR.format(b="2026-11-17 5:40:00 AM", c="call-2026-11-17-05.txt"))
probe("newer call only as partial (no end) - built before it",
      HDR.format(b="2026-11-17 5:52:13 AM", c="call-2026-11-17-05.txt"),
      ROWS + [{"name": "call-2026-11-17-06.txt", "kind": "partial"}])
probe("newest partial named, built before its (unknown) end",
      HDR.format(b="2026-11-17 9:00:00 AM", c="call-2026-11-17-06.txt"),
      ROWS + [{"name": "call-2026-11-17-06.txt", "kind": "partial"}])
probe("seq 99 vs 100 (string compare)", HDR.format(b="2026-11-17 5:52:13 AM", c="call-2026-11-17-99.txt"),
      [{"name": "call-2026-11-17-99.txt", "kind": "final", "call_end": "2026-11-17 5:00:00 AM MST"},
       {"name": "call-2026-11-17-100.txt", "kind": "final", "call_end": "2026-11-17 5:46:46 AM MST"}])
probe("built in the future (2027)", HDR.format(b="2027-01-01 5:52:13 AM", c="call-2026-11-17-05.txt"))
print("not testable through digest_check(): HOT_START pointer, box-vs-PC size/sha, SUMMARIES, last_call_closed.json"
      " (it takes no such inputs)")
