#!/usr/bin/env python3
"""Stage the PC call logs for the durable box archive (read-only on logs).

Reads every logs\\call-*.txt (including the in-progress one, read-only),
hashes the exact bytes read, and writes them plus manifest.json into
outbox\\stage.zip (written to a temp name, then swapped in). Nothing in
logs\\ is modified, moved, or deleted. Safe to run during a live call.

Then copy outbox\\stage.zip to the box and run there:
  python3 /workspace/opentrain/archive_call.py sync --zip <box path>

Usage:
  python archive_stage.py            # all call logs
  python archive_stage.py --legacy   # also logs\\archive-Call-Transcript-2026-11-12\\*
"""
import argparse, hashlib, json, os, socket, sys, zipfile
from datetime import datetime
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
LOG_DIR = APP_DIR / "logs"
OUTBOX = APP_DIR / "outbox"
LEGACY_DIR = LOG_DIR / "archive-Call-Transcript-2026-11-12"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--legacy", action="store_true")
    a = ap.parse_args()
    items = [("logs/" + p.name, p) for p in sorted(LOG_DIR.glob("call-*.txt")) if p.is_file()]
    if a.legacy and LEGACY_DIR.is_dir():
        items += [("legacy/archive-Call-Transcript-2026-11-12/" + p.name, p)
                  for p in sorted(LEGACY_DIR.iterdir()) if p.is_file()]
    OUTBOX.mkdir(exist_ok=True)
    tmp = OUTBOX / "stage.zip.tmp"
    entries = []
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, p in items:
            data = p.read_bytes()
            ended = b"\n# Ended " in data or data.startswith(b"# Ended ")
            entries.append({
                "arcname": arc, "source_path": str(p), "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "mtime": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
                "ended": ended,
            })
            z.writestr(arc, data)
        man = {"staged_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "host": socket.gethostname(), "entries": entries}
        z.writestr("manifest.json", json.dumps(man, indent=1))
    out = OUTBOX / "stage.zip"
    os.replace(tmp, out)
    zsha = hashlib.sha256(out.read_bytes()).hexdigest()
    print(json.dumps({"zip": str(out), "zip_sha256": zsha, "files": len(entries),
                      "in_progress": [e["arcname"] for e in entries
                                      if e["arcname"].startswith("logs/") and not e["ended"]]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
