#!/usr/bin/env python3
"""PcHostedPullSource: the BOX dials out to the PC capture host (pc_host.py) and PULLS audio from its /pull endpoint.

Created 2026-11-27, about 6:55 PM MST (America/Phoenix), Drayden, voice call 7af6abd8. Behind capture_source.CaptureSource
like every other source. STAGED, OFF: config/audio_cortex.json keeps active_source "pc_pipe" and pc_hosted_pull.enabled false.
It never publishes on 18795. Its optional fan-out (route_to_recognizer, default false) is the sibling port fanout_port (18800).

Direction: box -> PC over wss through the PC's quick tunnel (outbound from the box; the box's egress policy allows trycloudflare
hostnames, as the existing audio pipe shows). Nothing inbound to the box.
Address and pull ticket: found in the sealed hand-off on ntfy.sh (cortex_seal.py, topic and keys derived from the features
token), posted by the PC host. Neither is logged.
Accept gate: the box tells the PC host "accepting" about once a second only while ALL hold: active_source == "pc_hosted_pull",
pc_hosted_pull.enabled, Guest's here is off (same switch as the PC pipe; unreadable = paused). The PC host forwards nothing
otherwise and the page keeps the microphone closed.
Recovery: this class owns the box->PC-host reconnect for this source (2 s, doubling to 30 s, reset after a link that carried
frames). Registered in config/audio_pipe_maintenance.json; no other component reconnects it.

  python pc_hosted_pull.py probe [N]   handshake + N synthetic frames from the host (no microphone, no cortex feed)
  python pc_hosted_pull.py run         run as the source (refuses unless selector + enabled say so)
  python pc_hosted_pull.py status
"""
from __future__ import annotations

import asyncio
import collections
import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import browser_ingest as B  # noqa: E402
import cortex_seal as SEAL  # noqa: E402
from capture_source import CaptureSource, FAN_HDR, FRAME_FORMAT  # noqa: E402

TOKEN_PATH = Path(os.environ.get("IRIS_FEATURES_TOKEN") or "/workspace/iris/jobs/audio-enrich/secrets/features_token.txt")
STATUS_PATH = Path(os.environ.get("IRIS_PULL_STATUS") or "/dev/shm/iris-audio/pc_hosted_pull_status.json")
LOG_PATH = Path(os.environ.get("IRIS_PULL_LOG") or HERE / "logs" / "pc_hosted_pull.log")
# 2026-11-27 ~8:50 PM MST: a second instance pulls the SPEAKER feed (IrisCapture loopback = Iris's own voice) from a second
# PC host (port 8791, own tunnel, own sealed topic label). IRIS_PULL_PROFILE=speaker selects its config block, address cache
# and status/log files. It is never the active source: its gate is only its own enabled flag + Guest's switch.
PROFILE = os.environ.get("IRIS_PULL_PROFILE") or "main"
CFG_KEY = "pc_hosted_pull" if PROFILE == "main" else f"pc_hosted_pull_{PROFILE}"
ADDR_CACHE = Path("/dev/shm/iris-audio/pull_address.txt" if PROFILE == "main" else f"/dev/shm/iris-audio/pull_address_{PROFILE}.txt")
if PROFILE != "main":
    # its own sealed topic ONLY. (8:53 PM bug: without this the speaker instance read the MAIN host's address and
    # displaced the mic pull for 20 s.)
    os.environ["IRIS_CORTEX_SEAL_LABEL"] = PROFILE


def ws_url(base, path="/pull"):
    return base.replace("https://", "wss://").replace("http://", "ws://").rstrip("/") + path


class BoxGate:
    """accepting only when the box's selector says pc_hosted_pull + enabled + Guest not here."""

    def __init__(self, config_path=None):
        self.path = Path(config_path or B.CONFIG)

    def state(self):
        cfg = B.load_config(self.path)
        if B.guest_here(cfg):
            return {"accepting": False, "reason": "paused: guest_here is on", "active_source": cfg.get("active_source")}
        if not (cfg.get(CFG_KEY) or {}).get("enabled"):
            return {"accepting": False, "reason": "disabled on the box", "active_source": cfg.get("active_source")}
        if PROFILE == "main" and cfg.get("active_source") != "pc_hosted_pull":
            return {"accepting": False, "reason": f"active source is {cfg.get('active_source')}", "active_source": cfg.get("active_source")}
        return {"accepting": True, "reason": "active", "active_source": cfg.get("active_source")}


class PcHostedPullSource(CaptureSource):
    name = "pc_hosted_pull"

    def __init__(self, config_path=None, token_path=None, descriptor=None, status_path=None, log_path=None, gate=None):
        super().__init__()
        self.config_path = Path(config_path or B.CONFIG)
        self.token_path = Path(token_path or TOKEN_PATH)
        self._descriptor = descriptor            # test hook: callable -> {"url","pull_ticket"} or None
        self.status_path = Path(status_path or STATUS_PATH)
        self.log_path = log_path or LOG_PATH
        self.gate = gate or BoxGate(self.config_path)
        self.ring = B.Ring(30.0)
        self.fanout = None
        self.running = False
        self.connected = False
        self.thread = None
        self.loop = None
        self.stop_evt = None
        self.host_state = None
        self.stats = {"connects": 0, "frames": 0, "bytes": 0, "last_cap_t": None, "last_frame_t": None, "fail": 0, "last_error": None, "lat_ms": collections.deque(maxlen=200)}

    def _log(self, m):
        B.log(m, self.log_path)

    def discover(self):
        """{url, pull_ticket}. 2026-11-27 8:2x PM: the address may be hours old (ntfy only needs to have carried it once);
        the ticket is minted here from the shared features token, so a PC that cannot publish (HTTP 429) does not cut the link.
        The last good address is also kept in memory and in /dev/shm (an address is not a secret; a ticket is never stored)."""
        if self._descriptor:
            return self._descriptor()
        try:
            tok = self.token_path.read_text().strip()
        except Exception as e:
            self.stats["last_error"] = f"discover {type(e).__name__}"
            return None
        url = None
        try:
            d = SEAL.latest(tok, since="12h", max_age=12 * 3600)
            url = d["url"] if d else None
        except Exception as e:
            self.stats["last_error"] = f"discover {type(e).__name__}"
        cache = ADDR_CACHE
        if url:
            try:
                cache.write_text(url)
            except OSError:
                pass
        elif getattr(self, "_last_url", None):
            url = self._last_url
        else:
            try:
                url = cache.read_text().strip() or None
            except OSError:
                url = None
        if not url:
            return None
        self._last_url = url
        return {"url": url, "pull_ticket": SEAL.mint_pull_ticket(tok, 1800)}

    # --- CaptureSource
    def start(self):
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=lambda: asyncio.run(self._main()), name="pc-hosted-pull", daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False
        if self.loop and self.stop_evt:
            self.loop.call_soon_threadsafe(self.stop_evt.set)
        if self.thread:
            self.thread.join(10)

    def status(self):
        st = self.gate.state()
        lat = sorted(self.stats["lat_ms"])
        return {"source": self.name, "running": self.running, "capturing": self.connected and st["accepting"] and self.stats["frames"] > 0,
                "frame_format": self.frame_format.as_dict(), "connected": self.connected, "accepting": st["accepting"], "reason": st["reason"],
                "host_state": self.host_state, "connects": self.stats["connects"], "frames": self.stats["frames"],
                "bytes": self.stats["bytes"], "last_error": self.stats["last_error"], "ring_seconds": round(self.ring.seconds_held(), 2),
                "latency_ms_p50": lat[len(lat) // 2] if lat else None,
                "last_frame_t": self.stats.get("last_frame_t"),
                "fanout": None if self.fanout is None else dict(self.fanout.stats, port=self.fanout.port, clients=len(self.fanout.clients))}

    def _write_status(self):
        try:
            B._atomic(self.status_path, dict(self.status(), t=time.time()))
        except OSError:
            pass

    async def _main(self):
        from websockets.asyncio.client import connect
        self.loop = asyncio.get_running_loop()
        self.stop_evt = asyncio.Event()
        cfg = B.load_config(self.config_path).get(CFG_KEY) or {}
        if cfg.get("route_to_recognizer"):
            self.fanout = B.FrameFanout("127.0.0.1", int(cfg["fanout_port"]))
            await self.fanout.start()
        self.on_frames(self._sinks)
        back = 2.0
        while not self.stop_evt.is_set():
            carried = False
            try:
                d = await asyncio.get_running_loop().run_in_executor(None, self.discover)
                if not d:
                    self.stats["last_error"] = self.stats["last_error"] or "no sealed host address"
                    raise ConnectionError("no host address")
                # 2026-11-27 11:41 PM MST (call 36357d6c): ping_interval 0.2 s, ping_timeout 0.5 s.
                # Stall timeout from tonight's data is 0.20 s; ping_timeout uses a 0.5 s floor (2x the largest
                # observed path delay, 210.6 ms audio-latency p95). Old values: 20 / 60.
                # 2026-11-28 9:45 AM MST: 0.5 s was too tight (mic pull dropped 3x in 2 min idle; box->tunnel request RTT max 0.497 s,
                # median ~0.12-0.18 s). Floor rule 2 x max observed RTT = ~1.0 s. 9:55 AM: mic tunnel (not speaker) spikes to 1.26 s (5/185 >0.5 s, PC host local max 0.066 s, so it is the mic tunnel path) -> 1.0 s still dropped it every 1-3 min; 2 x 1.26 = 2.5 s -> ping_timeout 1.0, interval 0.5.
                async with connect(ws_url(d["url"]), compression=None, max_size=1 << 16, open_timeout=15, ping_interval=0.5, ping_timeout=2.5) as ws:
                    await ws.send(json.dumps({"type": "auth", "ticket": d["pull_ticket"], "role": "pull"}))
                    self.connected = True
                    self.stats["connects"] += 1
                    self._log("connected to the PC host")
                    acc = asyncio.create_task(self._accepts(ws))
                    try:
                        async for m in ws:
                            if isinstance(m, (bytes, bytearray)):
                                carried = self._frame(bytes(m)) or carried
                            else:
                                self.host_state = json.loads(m).get("type")
                    finally:
                        acc.cancel()
                    self.stats["last_error"] = None
            except Exception as e:
                self.stats["fail"] += 1
                self.stats["last_error"] = type(e).__name__
                self._log(f"pull ended: {type(e).__name__}: {str(e)[:160]}")   # 2026-11-28: log the close reason (code/keepalive)
            finally:
                if self.connected:
                    self._log("disconnected from the PC host; ring cleared")
                self.connected = False
                self.ring.clear()
            self._write_status()
            back = 2.0 if carried else min(30.0, back * 2)
            try:
                await asyncio.wait_for(self.stop_evt.wait(), back)
            except asyncio.TimeoutError:
                pass
        if self.fanout:
            await self.fanout.stop()

    async def _accepts(self, ws):
        last = None
        while True:
            st = self.gate.state()
            await ws.send(json.dumps({"type": "accept", "accepting": st["accepting"], "reason": st["reason"]}))
            if not st["accepting"]:
                self.ring.clear()
                if self.fanout:
                    self.fanout.set_paused(True)
            elif self.fanout and self.fanout.paused:
                self.fanout.set_paused(False)
            if last != st["accepting"]:
                self._log(f"accept -> {st['accepting']} ({st['reason']})")
                last = st["accepting"]
            self._write_status()
            await asyncio.sleep(1.0)

    def _frame(self, b):
        if len(b) < FAN_HDR.size + 2 or not self.gate.state()["accepting"]:
            return False                         # box-side belt and braces: nothing enters while not accepting
        cap_t, n = FAN_HDR.unpack_from(b)
        pcm = b[FAN_HDR.size:FAN_HDR.size + 2 * n]
        if len(pcm) != 2 * n or n > 1600:
            return False
        self.stats["frames"] += 1
        self.stats["bytes"] += len(b)
        self.stats["last_cap_t"] = cap_t
        now = time.time()
        self.stats["last_frame_t"] = now
        self.stats["lat_ms"].append((now - (cap_t + n / FRAME_FORMAT.sample_rate)) * 1000.0)
        self._emit(cap_t, pcm)
        # Flush status at least every 100 ms so the supervisor can see a 0.2 s stall (1 s accept-loop writes are too coarse).
        if now - float(self.stats.get("_status_flushed") or 0) >= 0.1:
            self.stats["_status_flushed"] = now
            self._write_status()
        return True

    def _sinks(self, cap_t, pcm):
        self.ring.push(cap_t, pcm)
        if self.fanout:
            self.fanout.publish(cap_t, pcm)


async def probe(url, ticket, n=50, timeout=20):
    """Handshake + N synthetic frames from the host. Never says accepting, never touches the cortex, no microphone."""
    from websockets.asyncio.client import connect
    out = {"handshake": False, "frames": 0, "bytes_ok": True, "rtt_ms": None, "t": time.time()}
    async with connect(ws_url(url), compression=None, max_size=1 << 16, open_timeout=15) as ws:
        await ws.send(json.dumps({"type": "auth", "ticket": ticket, "role": "pull"}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        out["handshake"] = ready.get("type") == "ready" and ready.get("format", {}).get("samples_per_frame") == 320
        t0 = time.time()
        await ws.send(json.dumps({"type": "tping", "c": t0 * 1000}))
        await ws.send(json.dumps({"type": "accept", "accepting": False, "reason": "probe"}))
        await ws.send(json.dumps({"type": "probe", "frames": n}))
        while True:
            m = await asyncio.wait_for(ws.recv(), timeout)
            if isinstance(m, (bytes, bytearray)):
                cap_t, cnt = FAN_HDR.unpack_from(m)
                out["frames"] += 1
                out["bytes_ok"] = out["bytes_ok"] and cnt == 320 and len(m) == FAN_HDR.size + 640
            else:
                j = json.loads(m)
                if j.get("type") == "tpong":
                    out["rtt_ms"] = round(time.time() * 1000 - j["c"], 1)
                if j.get("type") == "probe_end":
                    break
    out["probe_seconds"] = round(time.time() - out.pop("t"), 2)
    return out


def main(argv):
    cmd = argv[0] if argv else "status"
    if cmd == "probe":
        n = int(argv[1]) if len(argv) > 1 else 50
        d = SEAL.latest(TOKEN_PATH.read_text().strip())
        if not d:
            print(json.dumps({"handshake": False, "error": "no fresh sealed host address on ntfy (host not publishing?)"}))
            return 1
        r = asyncio.run(probe(d["url"], d["pull_ticket"], n))
        print(json.dumps(r))
        return 0 if r["handshake"] and r["frames"] == n and r["bytes_ok"] else 1
    if cmd == "run":
        st = BoxGate().state()
        if not st["accepting"]:
            print("refusing to run:", st["reason"])
            return 2
        src = PcHostedPullSource()
        src.start()
        try:
            while src.running:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        src.stop()
        return 0
    try:
        print(STATUS_PATH.read_text())
    except OSError:
        print("pc_hosted_pull: not running")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
