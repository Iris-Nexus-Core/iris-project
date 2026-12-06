"""Decoy process for real-process supervisor tests. Writes a heartbeat status file; never touches audio."""
import json, os, sys, time
marker, status, mode = sys.argv[1], sys.argv[2], sys.argv[3]
n = 0
while True:
    if not (mode == "hang" and n > 3):
        open(status + ".tmp", "w").write(json.dumps({"t": time.time(), "connected": True, "frames": n * 50}))
        os.replace(status + ".tmp", status)
    n += 1
    time.sleep(1)
