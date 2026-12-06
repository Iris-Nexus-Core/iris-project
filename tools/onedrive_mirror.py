#!/usr/bin/env python3
"""OneDrive mirror helper for /workspace/iris -> OneDrive GrokBot_Backup.
The upload itself goes through the user-Onedrive connector (create_or_update_file);
this script decides WHAT to upload and keeps the ledger.

  python3 onedrive_mirror.py plan              # list changed/new files needing upload (JSON)
  python3 onedrive_mirror.py record PATH...    # mark uploaded paths with their current mtime
Ledger: onedrive_mirror_ledger.json  {relative_path: mtime_float}
"""
import json, os, sys, re
ROOT = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(ROOT, 'onedrive_mirror_ledger.json')
MAX = 1_000_000
EXCL_DIRS = ('for-iris/', 'comm-sort/dl/', 'resources/', 'tax-review/')
def excluded(rel):
    base = os.path.basename(rel)
    return (rel.startswith(EXCL_DIRS) or '.bak' in base or re.fullmatch(r'preview-.*\.png', base) is not None
            or rel in ('onedrive_mirror_ledger.json',))
def load():
    return json.load(open(LEDGER)) if os.path.exists(LEDGER) else {}
def plan():
    led = load(); up = []; skip = []
    for d, _, fs in os.walk(ROOT):
        for f in fs:
            p = os.path.join(d, f); rel = os.path.relpath(p, ROOT)
            if excluded(rel): continue
            m = os.path.getmtime(p)
            if led.get(rel) == m: continue
            (skip if os.path.getsize(p) > MAX else up).append(rel)
    print(json.dumps({'upload': sorted(up), 'skip_too_large': sorted(skip)}, indent=1))
def record(paths):
    led = load()
    for rel in paths: led[rel] = os.path.getmtime(os.path.join(ROOT, rel))
    json.dump(led, open(LEDGER, 'w'), indent=1, sort_keys=True)
if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'record': record(sys.argv[2:])
    else: plan()
