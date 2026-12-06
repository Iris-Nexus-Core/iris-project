"""Loads the vendored provenance foundation (PROTOTYPE, not deployed).

foundation/provenance.py is a byte-for-byte copy of
jobs/memory-provenance/provenance.py (25/25 tests, 2026-11-18). It is vendored,
not edited, so this harness cannot change the original and the original cannot
change under this harness. foundation/ORIGINAL_SHA256.txt records the hash.
"""
import sys
from pathlib import Path

_F = Path(__file__).resolve().parent / "foundation"
if str(_F) not in sys.path:
    sys.path.insert(0, str(_F))

import provenance as pv  # noqa: E402

FOUNDATION_PATH = _F / "provenance.py"
