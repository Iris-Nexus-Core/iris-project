#!/usr/bin/env python3
"""End-to-end check of the REAL page in headless Chrome with a fake microphone (Chrome's built-in synthetic beep
device, no real mic). Temp config/ports/secret; the live receiver, recognizer and 18795 are never touched.

  python e2e_browser.py            page served on http://127.0.0.1 (localhost counts as a secure context)
  python e2e_browser.py --tunnel   same, but Chrome loads the page through a fresh box-side cloudflared quick tunnel
                                   over real HTTPS/WSS (tunnel is stopped at the end)
Writes the results to tests/last_e2e_results.json (no audio, no tickets)."""
from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path.insert(0, str(JOB))
sys.path.insert(0, str(HERE))
from test_browser_ingest import Env, free_port  # noqa: E402
import capture_source as CS  # noqa: E402
from websockets.sync.client import connect as sconnect  # noqa: E402


class CDP:
    def __init__(self, port):
        t0 = time.time()
        while True:
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                tab = [t for t in tabs if t["type"] == "page"][0]
                break
            except Exception:
                if time.time() - t0 > 20:
                    raise
                time.sleep(0.3)
        self.ws = sconnect(tab["webSocketDebuggerUrl"], max_size=None)
        self.n = 0

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv(timeout=30))
            if m.get("id") == self.n:
                return m

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("result", {}).get("value")


def wait(pred, timeout=20, step=0.2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return None


def main(argv):
    use_tunnel = "--tunnel" in argv
    res = {"mode": "https quick tunnel" if use_tunnel else "http://127.0.0.1 (secure context)", "checks": {}}
    env = Env(active="pc_pipe", enabled=True, route=True)
    env.src.start()
    tun = None
    chrome = None
    ud = tempfile.mkdtemp(prefix="cortex-e2e-chrome-")
    try:
        ticket = env.ticket()
        if use_tunnel:
            os.environ["IRIS_AUDIO_CORTEX_CONFIG"] = str(env.cfg)
            os.environ["IRIS_CORTEX_TUNNEL_STATE"] = str(env.root / "tunnel.json")
            import cortex_tunnel as T
            T.STATE = env.root / "tunnel.json"
            try:
                s = T.start()
            except RuntimeError as e:
                res["checks"]["tunnel_start"] = False
                res["tunnel_error"] = str(e)[:200]
                raise SystemExit(json.dumps(res, indent=1))
            tun = T
            base = s["url"]
            res["tunnel_url_scheme"] = "https"
            res["tunnel_healthz_ok"] = bool(wait(lambda: T.healthy(base), 30))
        else:
            base = f"http://127.0.0.1:{env.lp}"
        dbg = free_port()
        chrome = subprocess.Popen(["google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu", f"--remote-debugging-port={dbg}",
                                   f"--user-data-dir={ud}", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                                   "--no-first-run", "--no-default-browser-check", "about:blank"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cdp = CDP(dbg)
        cdp.call("Page.enable")
        cdp.call("Page.navigate", url=f"{base}/#t={ticket}")
        st = lambda: json.loads(cdp.js("JSON.stringify(window.__cortexStatus ? window.__cortexStatus() : null)") or "null")
        txt = lambda: cdp.js("document.getElementById('line').textContent")
        tail = lambda: cdp.js("document.getElementById('sub').textContent")

        # 1. standby: selector says pc_pipe -> page connects, shows standby, mic NEVER opens
        ok = wait(lambda: (st() or {}).get("uplink", {}).get("accepting") is False and (st() or {}).get("uplink", {}).get("conn") == "open", 30)
        res["checks"]["standby_connected_not_accepting"] = bool(ok)
        time.sleep(1.5)
        s = st()
        res["checks"]["standby_mic_not_opened"] = (s["micOn"] is False and s["source"]["state"] == "idle")
        res["checks"]["standby_text"] = txt()
        res["checks"]["standby_ingest_frames_zero"] = env.src.status()["frames"] == 0
        res["checks"]["ticket_removed_from_address_bar"] = "t=" not in (cdp.js("location.href") or "")

        # 2. selector -> browser: page opens mic by itself, frames reach ingest and the sibling fan-out
        got = []

        async def reader():
            r, w = await asyncio.open_connection("127.0.0.1", env.fp)
            buf = b""
            t_end = time.time() + 12
            while time.time() < t_end and len(got) < 250:
                try:
                    buf += await asyncio.wait_for(r.read(65536), 1)
                except asyncio.TimeoutError:
                    continue
                while len(buf) >= 12:
                    cap_t, n = CS.FAN_HDR.unpack_from(buf)
                    if len(buf) < 12 + 2 * n:
                        break
                    got.append((cap_t, time.time(), buf[12:12 + 2 * n]))
                    buf = buf[12 + 2 * n:]
            w.close()
        env.set_cfg(active_source="browser")
        t0 = time.time()
        asyncio.run(reader())
        s = st()
        i = env.src.status()
        res["checks"]["mic_opened_after_selector_flip"] = bool(s["micOn"] and s["source"]["state"] in ("capturing", "needs_gesture"))
        res["checks"]["page_state_after_flip"] = s["source"]["state"]
        res["checks"]["page_text"] = txt()
        res["checks"]["context_sample_rate"] = s["source"]["contextSampleRate"]
        res["checks"]["frames_at_ingest"] = i["frames"]
        res["checks"]["frames_at_fanout_reader"] = len(got)
        res["checks"]["frame_samples_all_320"] = all(len(p) == 640 for _, _, p in got) if got else False
        import array
        peak = 0
        if got:
            a = array.array("h")
            a.frombytes(b"".join(p for _, _, p in got))
            peak = max(abs(x) for x in a)
        res["checks"]["fanout_peak_int16"] = peak
        res["checks"]["audio_not_silent"] = peak > 1000
        res["checks"]["seq_gaps"] = i["gaps"]
        res["checks"]["aec_default_reported_by_page"] = i["aec"]
        res["checks"]["latency_ms_p50_p95"] = [i["latency_ms_p50"], i["latency_ms_p95"]]
        res["checks"]["clock"] = i["clock"]
        if got:
            lags = sorted((rt - ct) * 1000 for ct, rt, _ in got)
            res["checks"]["capture_to_fanout_ms_p50"] = round(lags[len(lags) // 2], 1)

        # 3. echo-cancellation toggle
        cdp.js("document.getElementById('aecoff').click()")
        ok = wait(lambda: env.src.status()["aec"] is False, 10)
        s = st()
        res["checks"]["aec_off_reaches_ingest"] = bool(ok)
        res["checks"]["aec_off_browser_granted_setting"] = "echoCancellation=false" if (s["source"]["settings"] or {}).get("echoCancellation") is False else "NOT OFF"
        res["checks"]["aec_off_warning_visible"] = cdp.js("!document.getElementById('warn').hidden")
        res["checks"]["aec_off_status_text"] = tail()
        time.sleep(1.2)
        f1 = env.src.status()["frames"]
        time.sleep(1.0)
        res["checks"]["frames_still_flow_after_toggle"] = env.src.status()["frames"] > f1
        cdp.js("document.getElementById('aecoff').click()")
        ok = wait(lambda: env.src.status()["aec"] is True, 10)
        res["checks"]["aec_back_on_reaches_ingest"] = bool(ok)
        res["checks"]["aec_on_warning_hidden"] = cdp.js("document.getElementById('warn').hidden")

        # 4. Guest pause: mic released, no more frames
        env.set_guest(True)
        ok = wait(lambda: st()["micOn"] is False and st()["source"]["state"] == "idle", 10)
        res["checks"]["guest_pause_releases_mic"] = bool(ok)
        res["checks"]["guest_pause_text"] = txt()
        f2 = env.src.status()["frames"]
        time.sleep(1.0)
        res["checks"]["guest_pause_no_new_frames"] = env.src.status()["frames"] == f2
        env.set_guest(False)
        ok = wait(lambda: st()["micOn"] is True, 10)
        res["checks"]["guest_resume_reopens_mic"] = bool(ok)

        # 5. selector back to pc_pipe: mic released again
        env.set_cfg(active_source="pc_pipe")
        ok = wait(lambda: st()["micOn"] is False and st()["source"]["state"] == "idle", 10)
        res["checks"]["selector_off_releases_mic"] = bool(ok)
        res["ingest_status_final"] = {k: v for k, v in env.src.status().items() if k in ("frames", "gaps", "bad_messages", "connections", "auth_fail")}
        cdp.ws.close()
    finally:
        if chrome:
            chrome.terminate()
            try:
                chrome.wait(10)
            except Exception:
                chrome.kill()
        if tun:
            tun.stop()
        env.src.stop()
        env.d.cleanup()
        shutil.rmtree(ud, ignore_errors=True)
    bad = [k for k, v in res["checks"].items() if v is False or v is None or v == "NOT OFF"]
    res["failed"] = bad
    out = HERE / ("last_e2e_tunnel_results.json" if use_tunnel else "last_e2e_results.json")
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
