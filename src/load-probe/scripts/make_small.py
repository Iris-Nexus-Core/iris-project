#!/usr/bin/env python3
"""Smaller sandbox copies (live HOT_START prefix, whole lines, + sentinel) to locate the Read-tool display threshold."""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
from pathlib import Path
L = Path(f"{PROJECT_ROOT}/ai-memory/hot/HOT_START.txt").read_text(encoding="utf-8").splitlines(keepends=True)
SB = Path(f"{PROJECT_ROOT}/jobs/load-probe/sandbox")
for tgt in (4000, 6000, 8000, 10000, 11000, 12000, 13000, 14000):
    out = ""
    for l in L:
        if len((out + l).encode()) + 60 > tgt: break
        out += l
    s = f"# END_OF_HOT_START sentinel size~{tgt} variant=prefix\n"
    out += s
    p = SB / f"small_{tgt:06d}.txt"; p.write_text(out, encoding="utf-8")
    n = out.count("\n"); w = len(str(n))
    print(p.name, len(out.encode()), n)
# (2nd pass, same method) targets 14500, 15000, 15200 were generated the same way to bracket the Read display threshold.
