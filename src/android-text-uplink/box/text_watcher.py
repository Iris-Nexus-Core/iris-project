#!/usr/bin/env python3
"""Text-uplink box watcher (copy of the audio pipe's box_watcher.py pattern, separate topic).

Waits for the PC relay's sealed 'start' announcement and launches text_receiver.py --connect
<url>/down --exit-when-done for it. NOT STARTED by default: whether the ntfy.sh hand-off is
acceptable under the no-third-party rule is an open decision. TEXTLINK_NTFY_BASE can point
it at a local fake (tests use 127.0.0.1). Stdlib only. Never prints the token or full URL.
Off switch: touch box/WATCHER_OFF, or kill the PID in box/text_watcher.pid.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "pc-staged"))
import textlink_common as tl  # noqa: E402

OFF = HERE / "WATCHER_OFF"
PIDF = HERE / "text_watcher.pid"
log = tl.log


def host(url):
    return url.split("//")[-1].split("/")[0].split(".")[0][:6] + "…"


def handle(obj, procs, extra_args=()):
    """Act on one unsealed announcement. Returns the Popen started, or None."""
    sid = str(obj.get("session", ""))
    url = str(obj.get("url", ""))
    if obj.get("type") == "start" and tl.SID_RE.match(sid) and url.startswith(("wss://", "ws://127.0.0.1:")):
        p = procs.get(sid)
        if p is None or p.poll() is not None:
            lf = open(HERE / f"text_receiver-{sid}.log", "a")
            procs[sid] = subprocess.Popen([sys.executable, "-u", str(HERE / "text_receiver.py"), "--connect", url,
                                           "--exit-when-done", *extra_args],
                                          cwd=str(ROOT), stdout=lf, stderr=subprocess.STDOUT)
            log(f"start {sid}: text receiver pid {procs[sid].pid} -> {host(url)}")
            return procs[sid]
    elif obj.get("type") == "stop":
        log(f"stop {sid} announced (receiver exits on the relay's bye)")
    return None


def main(extra_args=()):
    token = tl.load_token(HERE / "token")
    topic = tl.topic(token)
    PIDF.write_text(str(os.getpid()))
    procs: dict[str, subprocess.Popen] = {}
    since = str(int(time.time()) - 60)
    log("text watcher up; waiting for relay announcements")
    while not OFF.exists():
        try:
            with urllib.request.urlopen(f"{tl.ntfy_base()}/{topic}/json?since={since}", timeout=90) as r:
                for raw in r:
                    if OFF.exists():
                        break
                    try:
                        ev = json.loads(raw)
                    except Exception:
                        continue
                    if ev.get("event") != "message":
                        continue
                    since = ev.get("id", since)
                    obj = tl.unseal(token, ev.get("message", ""))
                    if not obj:
                        log("ignored an unsigned/stale/foreign message")
                        continue
                    handle(obj, procs, extra_args)
        except Exception as e:
            log(f"subscription dropped ({type(e).__name__}); reconnecting")
            time.sleep(3)
        for k, p in list(procs.items()):
            if p.poll() is not None:
                log(f"text receiver for {k} exited ({p.returncode})")
                procs.pop(k)
    log("WATCHER_OFF found; exiting")
    PIDF.unlink(missing_ok=True)


if __name__ == "__main__":
    main(tuple(sys.argv[1:]))
