#!/usr/bin/env python3
"""Stage the command that opens the capture page in Drayden's browser. It does NOT open anything and does NOT
run on his PC; it prints the command for Iris to run on the PC at call open (when she decides to).

Created 2026-11-27, about 6:30 PM MST (America/Phoenix), Drayden, voice call 7af6abd8.

  python open_page.py                 check tunnel + ingest, print the PowerShell command with the ticket HIDDEN
  python open_page.py --reveal        print the full command (the ticket is short-lived but is a credential: do not
                                      paste it into chat or logs; pass it straight to the PC shell call)
  python open_page.py --url-only      print only the page URL with the ticket (same warning)
  python open_page.py --ttl 3600      ticket lifetime in seconds (default: browser_capture.ticket_ttl_seconds)

The PC runs Windows PowerShell 5: the command is one Start-Process, no '&&'.
Run it on the PC with the Shell tool using machineId 07eec57a-1dd8-4bd1-948f-0e9450f43db0.
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cortex_tunnel as T  # noqa: E402
from browser_ingest import SourceSelector, load_config, mint_ticket  # noqa: E402


def build(ttl=None, reveal=False):
    s = T.read_state()
    if not s:
        raise SystemExit("tunnel is not running: python cortex_tunnel.py start")
    if not T.healthy(s["url"]):
        raise SystemExit("tunnel address does not answer /healthz (is browser_ingest.py run up?)")
    ttl = ttl or load_config()["browser_capture"]["ticket_ttl_seconds"]
    ticket = mint_ticket(ttl) if reveal else "<ticket-hidden>"
    url = f"{s['url']}/#t={ticket}"
    return url, f"Start-Process '{url}'"


def main(argv):
    ttl = None
    if "--ttl" in argv:
        ttl = float(argv[argv.index("--ttl") + 1])
    reveal = "--reveal" in argv or "--url-only" in argv
    url, cmd = build(ttl, reveal)
    st = SourceSelector().state()
    print(("URL: " + url) if "--url-only" not in argv else url)
    if "--url-only" not in argv:
        print("PowerShell (PC, machineId 07eec57a-1dd8-4bd1-948f-0e9450f43db0):", cmd)
        print(f"selector: {'ACCEPTING' if st['accepting'] else 'standby'} ({st['reason']}). "
              "The page opens either way; it only opens the microphone while accepting.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
