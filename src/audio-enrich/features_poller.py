#!/usr/bin/env python3
"""Box poller: fetch new measurement lines from the PC's read-only features server every poll_seconds (default 30)
into incoming/, where ingest.py picks them up. Built 2026-11-24 (about 11:46 PM MST), voice call 8d6121ae.

Measurements only: it can only ask for /files and /file/<features-*.jsonl>; lines are checked with ingest.validate()
before they are written (anything that is not a small feature line is dropped). No audio, no model, stdlib only.

  features_poller.py init-token      create secrets/features_token.txt (0600, 64 hex) if missing; never prints it
  features_poller.py run             loop; refuses while audio_enrich_enabled is false; config re-read each round
  features_poller.py once [--url U]  one round (U = server base URL, else the newest sealed address on ntfy.sh)
  features_poller.py status

Config (config/thinking_box.json -> audio_enrich): poll_seconds (30, clamped 5..600), sync_enabled (false = idle),
features_url (optional fixed URL instead of the ntfy hand-off).
"""
import json
import os
import re
import secrets
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "pc")]
import af_common  # noqa: E402
import ingest as I  # noqa: E402

TOKEN = HERE / "secrets" / "features_token.txt"
STATE = HERE / "state" / "poller_state.json"
NAME = re.compile(af_common.NAME_RE)


def log(msg):
    (HERE / "logs").mkdir(exist_ok=True)
    with open(HERE / "logs" / "poller.log", "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S MST") + " | " + msg + "\n")


def init_token():
    TOKEN.parent.mkdir(mode=0o700, exist_ok=True)
    if TOKEN.exists():
        print("token already exists:", TOKEN)
        return 0
    fd = os.open(TOKEN, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, secrets.token_hex(32).encode())
    os.close(fd)
    print("token created (not shown):", TOKEN)
    return 0


def read_token(path=TOKEN):
    t = Path(path).read_text().strip()
    if len(t) < 32:
        raise SystemExit("features token missing or too short")
    return t


def poll_cfg():
    try:
        blk = json.loads(I.CONFIG.read_text(encoding="utf-8")).get("audio_enrich") or {}
    except (OSError, ValueError):
        blk = {}
    try:
        ps = float(blk.get("poll_seconds", 30))
    except (TypeError, ValueError):
        ps = 30.0
    return {"enabled": blk.get("audio_enrich_enabled") is True, "sync_enabled": blk.get("sync_enabled") is True,
            "poll_seconds": min(600.0, max(5.0, ps)), "features_url": blk.get("features_url"),
            "speech_enabled": blk.get("speech_enabled") is True, "guest_here": blk.get("guest_here") is True,
            "incoming_dir": str(blk.get("incoming_dir") or HERE / "incoming")}


class Poller:
    def __init__(self, token, incoming, state_path=STATE, timeout=15):
        self.token, self.incoming, self.state_path, self.timeout = token, Path(incoming), Path(state_path), timeout
        try:
            self.st = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            self.st = {}
        self.st.setdefault("remote_offsets", {})
        self.st.setdefault("counts", {"rounds": 0, "lines": 0, "dropped": 0, "errors": 0})

    def _get(self, base, path):
        req = urllib.request.Request(base.rstrip("/") + path, headers={"Authorization": "Bearer " + self.token,
                                                                       "User-Agent": "iris-features-poller/1"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return r.read()

    def round(self, base, speech_enabled=True, guest_here=False):
        c = self.st["counts"]
        c["rounds"] += 1
        files = json.loads(self._get(base, "/files")).get("files", [])
        self.incoming.mkdir(parents=True, exist_ok=True)
        new = 0
        for f in files:
            name = f.get("name", "")
            if not NAME.match(name):
                continue
            off = int(self.st["remote_offsets"].get(name, 0))
            size = int(f.get("size", 0))
            if size < off:
                off = 0
            while size > off:
                data = self._get(base, f"/file/{urllib.parse.quote(name)}?offset={off}")
                if not data:
                    break
                keep = []
                for line in data.splitlines():
                    try:
                        rec = I.validate(json.loads(line), speech_enabled, guest_here)
                    except ValueError:
                        rec = None
                    if rec is None:
                        c["dropped"] += 1
                    else:
                        keep.append(json.dumps(rec, separators=(",", ":")))
                if keep:
                    with open(self.incoming / name, "a", encoding="utf-8") as out:
                        out.write("\n".join(keep) + "\n")
                off += len(data)
                new += len(keep)
                if len(data) < 1 << 20:
                    break
            self.st["remote_offsets"][name] = off
        c["lines"] += new
        self.st["last_ok"] = time.time()
        self.st["last_ok_human"] = time.strftime("%Y-%m-%d %I:%M:%S %p MST")
        I.atomic_write_json(self.state_path, self.st)
        return new


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "init-token":
        return init_token()
    if cmd == "status":
        try:
            print(json.dumps(json.loads(STATE.read_text()), indent=1)[:2000])
        except (OSError, ValueError):
            print("no poller state yet")
        print(json.dumps({k: v for k, v in poll_cfg().items() if k != "features_url"}))
        return 0
    if cmd in ("once", "run"):
        cfg = poll_cfg()
        if not cfg["enabled"] or (cmd == "run" and not cfg["sync_enabled"]):
            print("audio_enrich_enabled/sync_enabled is false: not polling")
            return 2
        token = read_token()
        p = Poller(token, cfg["incoming_dir"])
        url = argv[argv.index("--url") + 1] if "--url" in argv else None
        while True:
            cfg = poll_cfg()
            if cmd == "run" and (not cfg["enabled"] or not cfg["sync_enabled"]):
                log("disabled in config: exiting")
                return 0
            try:
                base = url or cfg.get("features_url") or af_common.latest_url(token)
                if base:
                    n = p.round(base, cfg["speech_enabled"], cfg["guest_here"])
                    if n:
                        log(f"{n} new line(s)")
                else:
                    log("no features server address yet")
            except Exception as e:
                p.st["counts"]["errors"] += 1
                log(f"round failed: {type(e).__name__}: {str(e)[:120]}")
            if cmd == "once":
                return 0
            time.sleep(cfg["poll_seconds"])
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
