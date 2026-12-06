#!/usr/bin/env python3
"""Box-side cloudflared quick tunnel for the capture page's HTTPS address.

Created 2026-11-27, about 6:25 PM MST (America/Phoenix), Drayden, voice call 7af6abd8.
This runs ON THE BOX and publishes the box's local ingest port (127.0.0.1:listen_port) at a public
https://<random>.trycloudflare.com address. Nothing runs on Drayden's PC and nothing tunnels from his PC.
It IS still a tunnel (outbound from the box to Cloudflare); that is how a browser on the PC reaches the box over HTTPS.
The address is public but useless without a ticket: the page is static and /ws needs a sealed, expiring ticket.

  python cortex_tunnel.py start     start (or report the one already running)
  python cortex_tunnel.py stop      stop only the tunnel this script started
  python cortex_tunnel.py status    pid, url, whether the url answers /healthz
  python cortex_tunnel.py url       print the current url

STATUS 2026-11-27 about 6:00 PM MST: on this box the tunnel does NOT come up (egress policy blocks Cloudflare's edge), so
`start` fails with an explanation. The code is staged for the day the box can reach the edge, or for a different
box-side publisher; see ai-memory/topics/Audio_Cortex_Browser_Capture.md section 5.

Quick-tunnel addresses change on every start. Keep the tunnel up between calls so the address, and the browser's
microphone permission for that address, stay the same.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from browser_ingest import load_config  # noqa: E402

BIN = Path(os.environ.get("CLOUDFLARED_BIN") or "/workspace/audio-cortex-tools/cloudflared")
STATE = Path(os.environ.get("IRIS_CORTEX_TUNNEL_STATE") or HERE / "state" / "tunnel.json")
LOG = Path(os.environ.get("IRIS_CORTEX_TUNNEL_LOG") or HERE / "logs" / "tunnel.log")
URL_RX = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_state():
    try:
        s = json.loads(STATE.read_text())
        return s if s.get("pid") and _alive(s["pid"]) else None
    except (OSError, ValueError):
        return None


def healthy(url, timeout=8):
    try:
        with urllib.request.urlopen(url + "/healthz", timeout=timeout) as r:
            return r.status == 200 and r.read().strip() == b"ok"
    except Exception:
        return False


def start(wait=40):
    s = read_state()
    if s:
        return s
    bc = load_config()["browser_capture"]
    LOG.parent.mkdir(parents=True, exist_ok=True)
    logf = open(LOG, "w")
    p = subprocess.Popen([str(BIN), "tunnel", "--no-autoupdate", "--protocol", "http2",
                          "--url", f"http://{bc['listen_host']}:{bc['listen_port']}"],
                         stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    t0 = time.time()
    url = None
    while time.time() - t0 < wait and p.poll() is None and not url:
        time.sleep(0.5)
        m = URL_RX.search(LOG.read_text(errors="ignore"))
        url = m.group(0) if m else None
    if not url:
        try:
            p.terminate()
        except OSError:
            pass
        raise RuntimeError("tunnel did not publish an address; see " + str(LOG))
    # A quick tunnel gets its NAME from api.trycloudflare.com first, then must connect to Cloudflare's edge. On the box
    # the sandbox egress policy refuses that second step (checked 2026-11-27: TLS to region1.v2.argotunnel.com is
    # reset on 7844, handshake-failure alert on 443, QUIC times out), so the name exists but nothing is reachable.
    # Only report success when the edge connection is really registered.
    while time.time() - t0 < wait and p.poll() is None and "Registered tunnel connection" not in LOG.read_text(errors="ignore"):
        time.sleep(0.5)
    if "Registered tunnel connection" not in LOG.read_text(errors="ignore"):
        try:
            p.terminate()
        except OSError:
            pass
        raise RuntimeError("tunnel got a name but could not connect to Cloudflare's edge (box egress policy?); "
                           "not reachable from outside. See " + str(LOG))
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state = {"pid": p.pid, "url": url, "started": time.time()}
    STATE.write_text(json.dumps(state))
    return state


def stop():
    s = read_state()
    if not s:
        return False
    os.kill(s["pid"], signal.SIGTERM)
    for _ in range(20):
        if not _alive(s["pid"]):
            break
        time.sleep(0.25)
    try:
        STATE.unlink()
    except OSError:
        pass
    return True


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "start":
        s = start()
        print(s["url"], "pid", s["pid"])
        return 0
    if cmd == "stop":
        print("stopped" if stop() else "not running")
        return 0
    if cmd == "url":
        s = read_state()
        print(s["url"] if s else "")
        return 0 if s else 1
    if cmd == "status":
        s = read_state()
        if not s:
            print("tunnel: not running")
            return 1
        print(f"tunnel: pid {s['pid']} {s['url']} reachable={healthy(s['url'])}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
