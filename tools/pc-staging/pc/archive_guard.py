#!/usr/bin/env python3
r"""archive_guard.py - disk guard for Iris call logs on Drayden's PC (Job 8, built 2026-11-13).

READ-ONLY BY DEFAULT. Plain run prints a report and changes nothing.

Rule (set by Drayden, 2026-11-13): the offload TRIGGER is the local disk holding
logs\ and context\ reaching 80% USED (used / total). An informational WARN starts
at 70% used, so there is room to plan before the trigger. Archival only, never
deletion: nothing from 11 Nov 2026 onward is ever lost.

What it checks
  - used % of the drive holding C:\Users\<PC_USER>\GrokBot-CallCapture
  - size of logs\ and context\ (informational)
  - every call log in logs\ against context\secured_hashes.json (exported from the
    box archive by `archive_call.py guard-export`, then CopyFromBox'd here). A log is
    "secured" only if its current sha256 is in that list.

Offload (only with --offload, and only when triggered, or with --force)
  1. Refuses unless every finished log is secured in the box archive (the newest,
     still-live log without "# Ended" is exempt and is not copied).
  2. Copies logs oldest-first to <portable>\Iris_Archive\logs\ and a dated copy of
     context\ to <portable>\Iris_Archive\context-<stamp>\. Portable = --dest, else
     D:\ if present, else the first removable drive. Never overwrites: same bytes ->
     skipped; different bytes -> written as .variant-<stamp>. Each copy is re-hashed.
  3. Appends one JSON line per file to <portable>\Iris_Archive\offload_manifest.jsonl.
  It NEVER deletes anything, on the PC or on the portable drive. Local pruning is
  left for Drayden to approve separately.

Usage
  python archive_guard.py                 report (read-only)
  python archive_guard.py --json          report as JSON
  python archive_guard.py --offload       copy to portable storage if TRIGGERED
  python archive_guard.py --offload --force --dest E:\   copy now regardless of level
Exit codes: 0 OK, 1 WARN, 2 TRIGGER, 3 offload refused/failed.
"""
import argparse, ctypes, hashlib, json, os, shutil, string, sys
from datetime import datetime
from pathlib import Path

BASE = Path(r"C:\Users\<PC_USER>\GrokBot-CallCapture")
LOGS = BASE / "logs"
CONTEXT = BASE / "context"
SECURED = CONTEXT / "secured_hashes.json"
WARN_PCT = 70.0      # informational early warning
TRIGGER_PCT = 80.0   # Drayden's rule: offload (copy) when disk >= 80% used
GB = 1024 ** 3


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def dir_size(p):
    t = 0
    for dp, _, fs in os.walk(p):
        for n in fs:
            try:
                t += os.path.getsize(os.path.join(dp, n))
            except OSError:
                pass
    return t


def is_ended(p):
    try:
        with open(p, "rb") as f:
            f.seek(max(0, os.path.getsize(p) - 4096))
            return b"# Ended" in f.read()
    except OSError:
        return False


def portable_dest(arg):
    if arg:
        return Path(arg)
    if os.path.exists("D:\\"):
        return Path("D:\\")
    try:
        gdt = ctypes.windll.kernel32.GetDriveTypeW
        for L in string.ascii_uppercase:
            r = f"{L}:\\"
            if os.path.exists(r) and gdt(r) == 2:  # DRIVE_REMOVABLE
                return Path(r)
    except Exception:
        pass
    return None


def report():
    du = shutil.disk_usage(BASE)
    pct = du.used / du.total * 100
    level = "TRIGGER" if pct >= TRIGGER_PCT else "WARN" if pct >= WARN_PCT else "OK"
    secured = {}
    src_note = "missing"
    if SECURED.exists():
        d = json.loads(SECURED.read_text(encoding="utf-8"))
        src_note = d.get("generated_at", "?")
        for name, lst in d.get("secured", {}).items():
            secured[name] = {x["sha256"] for x in lst}
    logs = sorted(LOGS.glob("call-*.txt"), key=lambda p: (p.stat().st_mtime, p.name))
    rows = []
    for i, p in enumerate(logs):
        h = sha(p)
        live = (i == len(logs) - 1) and not is_ended(p)
        rows.append({"name": p.name, "bytes": p.stat().st_size, "sha256": h,
                     "secured": h in secured.get(p.name, set()), "live": live})
    unsecured = [r["name"] for r in rows if not r["secured"] and not r["live"]]
    return {
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "drive": os.path.splitdrive(str(BASE))[0] or str(BASE),
        "total_gb": round(du.total / GB, 1), "used_gb": round(du.used / GB, 1),
        "free_gb": round(du.free / GB, 1), "used_pct": round(pct, 1),
        "warn_pct": WARN_PCT, "trigger_pct": TRIGGER_PCT, "level": level,
        "logs_mb": round(dir_size(LOGS) / 2**20, 2), "context_mb": round(dir_size(CONTEXT) / 2**20, 2),
        "log_files": len(rows), "secured_list_generated": src_note,
        "unsecured_finished_logs": unsecured,
        "live_log": next((r["name"] for r in rows if r["live"]), None),
        "portable_dest": str(portable_dest(None) or "none found"),
        "_rows": rows,
    }


def copy_one(src, dest_dir, manifest, h=None):
    dest_dir.mkdir(parents=True, exist_ok=True)
    h = h or sha(src)
    dest = dest_dir / src.name
    if dest.exists():
        if sha(dest) == h:
            return "skip"
        dest = dest_dir / f"{src.stem}.variant-{datetime.now():%Y%m%d-%H%M%S}{src.suffix}"
    shutil.copy2(src, dest)
    if sha(dest) != h:
        raise SystemExit(f"VERIFY FAILED: {dest}")
    with open(manifest, "a", encoding="utf-8") as f:
        f.write(json.dumps({"copied_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                            "source": str(src), "dest": str(dest), "bytes": src.stat().st_size,
                            "sha256": h}) + "\n")
    return "copied"


def offload(rep, dest_arg, force):
    if rep["level"] != "TRIGGER" and not force:
        print(f"offload: not triggered ({rep['used_pct']}% < {TRIGGER_PCT}%). Nothing copied.")
        return 0
    if rep["secured_list_generated"] == "missing":
        print("offload REFUSED: context\\secured_hashes.json missing. Run box sync + guard-export first.")
        return 3
    if rep["unsecured_finished_logs"]:
        print("offload REFUSED: not yet secured in box archive:", ", ".join(rep["unsecured_finished_logs"]))
        print("Run the end-of-call archive sync, then archive_call.py guard-export, copy it here, retry.")
        return 3
    dest = portable_dest(dest_arg)
    if not dest or not dest.exists():
        print("offload REFUSED: no portable drive (plug in a USB drive or pass --dest X:\\).")
        return 3
    root = dest / "Iris_Archive"
    man = root / "offload_manifest.jsonl"
    root.mkdir(parents=True, exist_ok=True)
    n = {"copied": 0, "skip": 0}
    for r in rep["_rows"]:  # oldest first
        if r["live"]:
            continue
        n[copy_one(LOGS / r["name"], root / "logs", man, r["sha256"])] += 1
    snap = root / f"context-{datetime.now():%Y%m%d-%H%M%S}"
    for p in sorted(CONTEXT.iterdir()):
        if p.is_file():
            n[copy_one(p, snap, man)] += 1
    print(f"offload DONE to {root}: {n['copied']} copied, {n['skip']} already there. Nothing deleted.")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--offload", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dest")
    a = ap.parse_args()
    rep = report()
    if a.json:
        print(json.dumps({k: v for k, v in rep.items() if k != "_rows"}, indent=1))
    else:
        print(f"[{rep['level']}] {rep['drive']} {rep['used_pct']}% used "
              f"({rep['used_gb']} of {rep['total_gb']} GB, {rep['free_gb']} GB free); "
              f"warn at {WARN_PCT}%, offload trigger at {TRIGGER_PCT}%")
        print(f"logs\\ {rep['logs_mb']} MB in {rep['log_files']} call logs; context\\ {rep['context_mb']} MB")
        print(f"secured list: {rep['secured_list_generated']}; live log: {rep['live_log']}; "
              f"unsecured finished logs: {', '.join(rep['unsecured_finished_logs']) or 'none'}")
        print(f"portable storage: {rep['portable_dest']}")
    if a.offload:
        return offload(rep, a.dest, a.force)
    return {"OK": 0, "WARN": 1, "TRIGGER": 2}[rep["level"]]


if __name__ == "__main__":
    sys.exit(main())
