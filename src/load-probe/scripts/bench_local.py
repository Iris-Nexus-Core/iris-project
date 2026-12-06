#!/usr/bin/env python3
"""Local load-path benchmark on sandbox copies (read-only on live files).
For each sandbox file: full read + decode + parse timing (N runs), sentinel/last-line check,
freshness_gate.py H1 result (pointed at the sandbox copy, --dry-run), hot_tables START_LIMIT policy."""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import hashlib, json, re, statistics as st, subprocess, sys, time
from pathlib import Path
SB = Path(f"{PROJECT_ROOT}/jobs/load-probe/sandbox")
GATE = f"{PROJECT_ROOT}/jobs/freshness-gate/freshness_gate.py"
LIVE = Path(f"{PROJECT_ROOT}/ai-memory/hot/HOT_START.txt")
sys.path.insert(0, str(PROJECT_ROOT))
START_LIMIT = 16384  # mirrors hot_tables.py line 24 (read, not imported, so its build cannot run)
assert re.search(r"START_LIMIT = 4096, 16384", Path(f"{PROJECT_ROOT}/core/hot_tables.py").read_text())
HDR = re.compile(r"^(#{1,6}) ", re.M); BUL = re.compile(r"^\s*- ([^:]{1,80}):", re.M); REF = re.compile(r"§\d+|AM:[\w/.]+|call-\d{4}-\d\d-\d\d-\d+\.txt")
N = int(sys.argv[1]) if len(sys.argv) > 1 else 300
live_tail = LIVE.read_text(encoding="utf-8").splitlines()[-1]

def once(p):
    t0 = time.perf_counter_ns()
    b = p.read_bytes(); t1 = time.perf_counter_ns()
    s = b.decode("utf-8"); ls = s.splitlines(); t2 = time.perf_counter_ns()
    h = len(HDR.findall(s)); e = len(BUL.findall(s)); r = len(REF.findall(s)); t3 = time.perf_counter_ns()
    return (t1 - t0) / 1e3, (t2 - t1) / 1e3, (t3 - t2) / 1e3, (t3 - t0) / 1e3, ls, h, e, r

rows = []
for p in sorted(SB.glob("*.txt")):
    runs = [once(p) for _ in range(N)]
    tot = sorted(x[3] for x in runs)
    ls, h, e, r = runs[0][4], runs[0][5], runs[0][6], runs[0][7]
    last = ls[-1]
    end_ok = last.startswith("# END_OF_HOT_START") if "livecopy" not in p.name else last == live_tail
    g = []
    for _ in range(9):
        t0 = time.perf_counter(); cp = subprocess.run([sys.executable, GATE, "--hot-start", str(p), "--dry-run"], capture_output=True, text=True); g.append((time.perf_counter() - t0) * 1e3)
    h1 = [l.strip() for l in cp.stdout.splitlines() if "[H1]" in l] or ["H1 pass (no H1 line)"]
    t0 = time.perf_counter(); c = subprocess.run(["cat", str(p)], capture_output=True); cat_ms = (time.perf_counter() - t0) * 1e3
    rows.append({"file": p.name, "bytes": p.stat().st_size, "lines": len(ls), "max_line_bytes": max(len(x.encode()) for x in ls),
                 "headers": h, "bullets": e, "xrefs": r, "end_marker_ok": end_ok, "cat_bytes_ok": len(c.stdout) == p.stat().st_size,
                 "read_us_med": round(st.median(x[0] for x in runs), 1), "decode_split_us_med": round(st.median(x[1] for x in runs), 1),
                 "parse_us_med": round(st.median(x[2] for x in runs), 1), "total_us_med": round(st.median(tot), 1),
                 "total_us_p10": round(tot[len(tot)//10], 1), "total_us_p90": round(tot[9*len(tot)//10], 1),
                 "gate_ms_med": round(st.median(g), 1), "gate_ms_min": round(min(g), 1), "gate_ms_max": round(max(g), 1),
                 "gate_H1": h1[0][:140], "hot_tables_build_policy": "REFUSED (>16384)" if p.stat().st_size > START_LIMIT else "allowed",
                 "sha256": hashlib.sha256(p.read_bytes()).hexdigest()[:12]})
json.dump(rows, open(f"{PROJECT_ROOT}/jobs/load-probe/data/bench_local.json", "w"), indent=1)
cols = ["file", "bytes", "lines", "max_line_bytes", "end_marker_ok", "total_us_med", "total_us_p10", "total_us_p90", "gate_ms_med", "gate_H1", "hot_tables_build_policy"]
print("\t".join(cols))
for r in rows:
    print("\t".join(str(r[c]) for c in cols))
