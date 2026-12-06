#!/usr/bin/env python3
"""Audio-features sync server (Drayden's PC). STAGED; not running until Drayden approves (after the call).

Built 2026-11-24 (about 11:45 PM MST), voice call 8d6121ae. Stdlib only.
A tiny READ-ONLY, token-protected HTTP endpoint that serves ONLY the measurement files written by
audio_features_pc.py (outbox\\features-YYYYMMDD-HHMMSS.jsonl). It cannot serve audio, any other file, or a directory
listing beyond those names. Bound to 127.0.0.1; reached from the box through its OWN cloudflared quick tunnel (a second
cloudflared process using ..\\audio-pipe\\cloudflared.exe read-only; the running audio pipe is not touched).

  GET /files                       -> {"files": [{"name", "size"}...]}           (Authorization: Bearer <token>)
  GET /file/<name>?offset=N        -> bytes N.. (at most 1 MiB, cut at the last newline)

Token: features_token.txt in this folder (never printed; its own token, not the audio pipe's).
Address hand-off: sealed {"type": "features-start"|"features-alive", "url"} to ntfy.sh every 4 minutes (--no-ntfy to
skip). Stop: create STOP_SERVER in this folder, or Ctrl+C. Log: features_server.log.
Usage: python features_server.py [--tunnel] [--port 8768] [--no-ntfy]
"""
import argparse
import hmac
import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import af_common  # noqa: E402

MAX_BYTES = 1 << 20
NAME = re.compile(af_common.NAME_RE)


def log(msg):
    try:
        with open(HERE / "features_server.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg + "\n")
    except OSError:
        pass


def make_handler(outbox, token):
    want = ("Bearer " + token).encode()
    outbox = Path(outbox).resolve()

    class H(BaseHTTPRequestHandler):
        server_version = "iris-features/1"
        sys_version = ""

        def log_message(self, fmt, *a):
            pass

        def _send(self, code, body=b"", ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self):
            got = (self.headers.get("Authorization") or "").encode()
            if not hmac.compare_digest(got, want):
                log("rejected a request without the right token")
                return self._send(401, b'{"error":"unauthorized"}')
            u = urlparse(self.path)
            if u.path == "/files":
                files = [{"name": p.name, "size": p.stat().st_size} for p in sorted(outbox.glob("features-*.jsonl"))
                         if NAME.match(p.name)]
                return self._send(200, json.dumps({"files": files, "t": time.time()}).encode())
            if u.path.startswith("/file/"):
                name = u.path[len("/file/"):]
                if not NAME.match(name):
                    return self._send(404, b'{"error":"not found"}')
                p = (outbox / name).resolve()
                if p.parent != outbox or not p.is_file():
                    return self._send(404, b'{"error":"not found"}')
                try:
                    off = max(0, int((parse_qs(u.query).get("offset") or ["0"])[0]))
                except ValueError:
                    return self._send(400, b'{"error":"bad offset"}')
                with open(p, "rb") as fh:
                    fh.seek(off)
                    data = fh.read(MAX_BYTES)
                end = data.rfind(b"\n")
                data = data[:end + 1] if end >= 0 else b""
                return self._send(200, data, "application/x-ndjson")
            return self._send(404, b'{"error":"not found"}')

        def do_POST(self):
            self._send(405, b'{"error":"read only"}')

        do_PUT = do_DELETE = do_PATCH = do_POST

    return H


def start_tunnel(port):
    exe = HERE.parent / "audio-pipe" / "cloudflared.exe"
    if not exe.exists():
        raise SystemExit("cloudflared.exe not found in ..\\audio-pipe")
    lf = open(HERE / "cloudflared_features.log", "w", encoding="utf-8")
    proc = subprocess.Popen([str(exe), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
                            stdout=lf, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(60):
        time.sleep(1)
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", (HERE / "cloudflared_features.log").read_text(errors="ignore"))
        if m:
            return proc, m.group(0)
    return proc, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8768)
    ap.add_argument("--tunnel", action="store_true")
    ap.add_argument("--no-ntfy", action="store_true")
    ap.add_argument("--outbox", default=str(HERE / "outbox"))
    ap.add_argument("--token-file", default=str(HERE / "features_token.txt"))
    a = ap.parse_args()
    token = Path(a.token_file).read_text().strip()
    if len(token) < 32:
        raise SystemExit("features_token.txt missing or too short")
    Path(a.outbox).mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.outbox, token))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"serving {a.outbox} read-only on 127.0.0.1:{a.port}")
    tun, url = (None, None)
    if a.tunnel:
        tun, url = start_tunnel(a.port)
        log(f"tunnel {'up' if url else 'URL not seen yet; see cloudflared_features.log'}")
    stop = HERE / "STOP_SERVER"
    last_pub, kind = 0.0, "features-start"
    try:
        while not stop.exists():
            if url and not a.no_ntfy and time.time() - last_pub >= 240:
                try:
                    af_common.publish(token, {"type": kind, "url": url})
                    kind = "features-alive"
                    last_pub = time.time()
                except Exception as e:
                    log(f"ntfy publish failed: {type(e).__name__}")
                    last_pub = time.time() - 180
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        if url and not a.no_ntfy:
            try:
                af_common.publish(token, {"type": "features-stop"})
            except Exception:
                pass
        srv.shutdown()
        if tun:
            tun.terminate()
        log("stopped")


if __name__ == "__main__":
    main()
