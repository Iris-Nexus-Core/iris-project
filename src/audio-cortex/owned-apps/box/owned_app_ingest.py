#!/usr/bin/env python3
"""Owned-app ingest (box side): OwnedAppCaptureSource.windows and OwnedAppCaptureSource.android.

Created 2026-11-27, about 5:52-6:00 PM MST (America/Phoenix), at Drayden's direction on voice call 7af6abd8.
STAGED, NOT LIVE. Nothing starts this file. With no "owned_app_capture" block in config/audio_cortex.json it refuses
all audio ("standby: owned-app capture is disabled"). It never touches the live PC pipe, receiver (18795),
recognizer, or the sibling browser ingest (18797/18796).

Reuse, not re-invention: wire protocol v1, tickets, Ring, FrameFanout and the Guest switch are IMPORTED from the
sibling's jobs/audio-cortex/browser_ingest.py (never edited). The only additions are:
  * Routing by two optional auth fields, "source" ("owned_app.windows" | "owned_app.android") and "stream"
    ("mic" | "outbound"). One live connection per (source, stream); same busy (4409) / replaced (4410) rules.
  * A separate ticket secret (owned-apps/box/secrets/owned_app_secret.txt) so revoking the apps never revokes the
    browser page, and the reverse. Default ticket life 30 days (a resident app; rotate to revoke).
  * The outbound tap (what plays on the device's speaker: Iris's voice, and anything else playing) is its OWN
    CaptureSource and is never mixed into the mic stream and never routed to the recognizer.

Selector rule (fails closed; a pure read of config + the Guest switch):
  accepting for (source, stream) only if  owned_app_capture.enabled  AND  active_source == "owned_app"
  AND  owned_app_capture.active_platform == the source's platform  AND  guest_here is false
  AND  (stream == "mic"  OR  owned_app_capture.outbound_enabled).
  NOTE: the sibling SourceSelector.set_active() refuses "owned_app" today; flipping active_source to owned_app is a
  reconciliation step (see PROTOCOL_ASSUMPTIONS.md), done by hand with Drayden's OK.

Raw audio stays in memory (30 s ring per stream). No voiceprints. Logs hold metadata only.

  python owned_app_ingest.py run | status | mint [ttl_s] | rotate
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORTEX = HERE.parent.parent            # jobs/audio-cortex
sys.path.insert(0, str(CORTEX))
import browser_ingest as BI           # noqa: E402  (sibling module, imported read-only)
from capture_source import CaptureSource, FRAME_FORMAT  # noqa: E402

SECRET_PATH = Path(os.environ.get("IRIS_OWNED_APP_SECRET") or HERE / "secrets" / "owned_app_secret.txt")
LOG_PATH = Path(os.environ.get("IRIS_OWNED_APP_LOG") or CORTEX / "logs" / "owned_app_ingest.log")
STATUS_PATH = Path(os.environ.get("IRIS_OWNED_APP_STATUS") or "/dev/shm/iris-audio/owned_app_status.json")
PLATFORMS = ("windows", "android")
STREAMS = ("mic", "outbound")
DEFAULTS = {"enabled": False, "active_platform": "windows", "listen_host": "127.0.0.1", "listen_port": 18798,
            "outbound_enabled": True, "route_to_recognizer": False, "fanout_port": 18799,
            "ticket_ttl_seconds": 30 * 86400, "ring_seconds": 30.0, "max_msg_samples": 1600}


def load_cfg(path=None):
    cfg = BI.load_config(path)
    blk = dict(DEFAULTS)
    raw = cfg.get("owned_app_capture")
    if isinstance(raw, dict):
        blk.update({k: v for k, v in raw.items() if not k.startswith("_")})
    cfg["owned_app_capture"] = blk
    return cfg


def source_id(platform):
    return f"owned_app.{platform}"


class OwnedAppSelector:
    def __init__(self, path=None):
        self.path = path

    def state(self, src, stream):
        cfg = load_cfg(self.path)
        oc = cfg["owned_app_capture"]
        plat = src.split(".", 1)[1] if src.startswith("owned_app.") else None
        active = cfg.get("active_source")
        if plat not in PLATFORMS or stream not in STREAMS:
            return {"accepting": False, "reason": "standby: unknown source/stream (fail closed)", "active_source": active}
        if BI.guest_here(cfg):
            return {"accepting": False, "reason": "paused: guest_here is on", "active_source": active}
        if not oc.get("enabled"):
            return {"accepting": False, "reason": "standby: owned-app capture is disabled", "active_source": active}
        if active != "owned_app":
            return {"accepting": False, "reason": f"standby: active source is {active}", "active_source": active}
        if oc.get("active_platform") != plat:
            return {"accepting": False, "reason": f"standby: active owned app is {oc.get('active_platform')}",
                    "active_source": active}
        if stream == "outbound" and not oc.get("outbound_enabled"):
            return {"accepting": False, "reason": "standby: outbound tap is disabled", "active_source": active}
        return {"accepting": True, "reason": "active", "active_source": active}


class OwnedAppCaptureSource(CaptureSource):
    """One (platform, stream). Use OwnedAppCaptureSource.windows(ingest) / .android(ingest, stream="outbound")."""
    platform = None
    windows = None     # set below to the subclasses
    android = None

    def __init__(self, ingest, stream="mic"):
        super().__init__()
        assert stream in STREAMS
        self.ingest, self.stream = ingest, stream
        self.name = source_id(self.platform) + ("" if stream == "mic" else ".outbound")
        self.ring = BI.Ring(30.0)
        self.frames = 0
        self.last_cap_t = None
        ingest.register(self)

    def start(self):
        self.ingest.start()

    def stop(self):
        self.ingest.release()

    def status(self):
        st = self.ingest.selector.state(source_id(self.platform), self.stream)
        conn = self.ingest.conns.get((source_id(self.platform), self.stream))
        return {"source": self.name, "running": self.ingest.running,
                "capturing": bool(conn and conn["capturing"] and st["accepting"]),
                "accepting": st["accepting"], "reason": st["reason"], "frame_format": self.frame_format.as_dict(),
                "client_connected": conn is not None, "frames": self.frames, "last_cap_t": self.last_cap_t,
                "ring_seconds": round(self.ring.seconds_held(), 2), "stream": self.stream,
                "mixed_into_mic": False if self.stream == "outbound" else None}

    def _push(self, cap_t, pcm):
        self.frames += 1
        self.last_cap_t = cap_t
        self.ring.push(cap_t, pcm)
        self._emit(cap_t, pcm)


class _Windows(OwnedAppCaptureSource):
    platform = "windows"


class _Android(OwnedAppCaptureSource):
    platform = "android"


OwnedAppCaptureSource.windows = _Windows
OwnedAppCaptureSource.android = _Android


class OwnedAppIngest:
    """One server (one port, one box tunnel) for every owned-app source. Thread + own loop, like BrowserCaptureSource."""

    def __init__(self, config_path=None, secret_path=None, status_path=None, log_path=None):
        self.config_path, self.secret_path = config_path, Path(secret_path or SECRET_PATH)
        self.status_path, self.log_path = Path(status_path or STATUS_PATH), Path(log_path or LOG_PATH)
        self.selector = OwnedAppSelector(config_path)
        self.sources = {}          # (source_id, stream) -> OwnedAppCaptureSource
        self.conns = {}            # (source_id, stream) -> {"ws","last_rx","capturing","clock","last_seq"}
        self.refs = 0
        self.running = False
        self.ready = threading.Event()
        self.loop = self.thread = self.stop_evt = self.server = self.fanout = None
        self.port = None
        self.fail_count = 0
        self.stats = {"auth_fail": 0, "busy": 0, "bad": 0, "dropped_not_accepting": 0, "gaps": 0}

    def _log(self, m):
        BI.log(m, self.log_path)

    def register(self, src):
        self.sources[(source_id(src.platform), src.stream)] = src

    def source(self, platform, stream="mic"):
        key = (source_id(platform), stream)
        if key not in self.sources:
            (OwnedAppCaptureSource.windows if platform == "windows" else OwnedAppCaptureSource.android)(self, stream)
        return self.sources[key]

    def start(self):
        self.refs += 1
        if self.running:
            return
        self.ready.clear()
        self.thread = threading.Thread(target=lambda: asyncio.run(self._main()), name="owned-app-ingest", daemon=True)
        self.thread.start()
        if not self.ready.wait(10):
            raise RuntimeError("owned-app ingest did not start")

    def release(self):
        self.refs = max(0, self.refs - 1)
        if self.refs == 0:
            self.shutdown()

    def shutdown(self):
        if self.loop and self.stop_evt:
            self.loop.call_soon_threadsafe(self.stop_evt.set)
        if self.thread:
            self.thread.join(10)

    async def _main(self):
        from websockets.asyncio.server import serve
        self.loop = asyncio.get_running_loop()
        self.stop_evt = asyncio.Event()
        oc = load_cfg(self.config_path)["owned_app_capture"]
        for p in PLATFORMS:
            for s in STREAMS:
                self.source(p, s).ring = BI.Ring(oc["ring_seconds"])
        if oc.get("route_to_recognizer"):
            if int(oc["fanout_port"]) in (18795, 18796):
                raise ValueError("refusing to bind the PC pipe or browser fan-out port")
            self.fanout = BI.FrameFanout(oc["listen_host"], int(oc["fanout_port"]))
            await self.fanout.start()
        self.server = await serve(self._handler, oc["listen_host"], int(oc["listen_port"]),
                                  process_request=self._process_request, compression=None, max_size=1 << 16,
                                  **BI.PING_KW)
        self.port = self.server.sockets[0].getsockname()[1]
        self.running = True
        self._log(f"owned-app ingest up on {oc['listen_host']}:{self.port}")
        self.ready.set()
        tick = asyncio.create_task(self._ticker())
        await self.stop_evt.wait()
        tick.cancel()
        self.server.close()
        await self.server.wait_closed()
        if self.fanout:
            await self.fanout.stop()
        for src in self.sources.values():
            src.ring.clear()
        self.running = False
        self._write_status()
        self._log("owned-app ingest stopped")

    def _process_request(self, conn, request):
        from http import HTTPStatus
        path = request.path.split("?", 1)[0]
        if path == "/ws":
            if request.headers.get("Origin"):
                return conn.respond(HTTPStatus.FORBIDDEN, "browser origins are not served here\n")   # apps only
            return None
        if path == "/healthz":
            return conn.respond(HTTPStatus.OK, "ok\n")
        return conn.respond(HTTPStatus.NOT_FOUND, "not found\n")

    def status(self):
        return {"running": self.running, "port": self.port, "t": time.time(), "stats": dict(self.stats),
                "sources": {src.name: src.status() for src in self.sources.values()}}

    def _write_status(self):
        try:
            BI._atomic(self.status_path, self.status())
        except OSError:
            pass

    def _state_msg(self, typ, st):
        return {"type": typ, "v": 1, "accepting": st["accepting"], "reason": st["reason"],
                "format": FRAME_FORMAT.as_dict(), "aec_default": False, "allow_aec_off": True}

    async def _ticker(self):
        last = {}
        while True:
            await asyncio.sleep(1.0)
            for key, c in list(self.conns.items()):
                st = self.selector.state(*key)
                if not st["accepting"]:
                    self.sources[key].ring.clear()
                k = (st["accepting"], st["reason"])
                if last.get(key) != k:
                    last[key] = k
                    try:
                        await c["ws"].send(json.dumps(self._state_msg("state", st)))
                    except Exception:
                        pass
            if self.fanout:
                st = self.selector.state(source_id(load_cfg(self.config_path)["owned_app_capture"]["active_platform"]), "mic")
                self.fanout.set_paused(not st["accepting"])
            self._write_status()

    async def _handler(self, ws):
        try:
            raw = await asyncio.wait_for(ws.recv(), 5)
            msg = json.loads(raw) if isinstance(raw, str) else {}
        except Exception:
            await ws.close(4400, "auth required")
            return
        if msg.get("type") != "auth" or not BI.verify_ticket(msg.get("ticket"), secret_path=self.secret_path):
            self.stats["auth_fail"] += 1
            self.fail_count += 1
            self._log("auth refused")
            await asyncio.sleep(min(5.0, 0.5 * self.fail_count))
            await ws.close(4401, "unauthorized")
            return
        self.fail_count = 0
        key = (str(msg.get("source") or ""), str(msg.get("stream") or "mic"))
        if key not in self.sources:
            self.stats["bad"] += 1
            await ws.close(4400, "unknown source/stream")
            return
        old = self.conns.get(key)
        if old is not None and time.time() - old["last_rx"] < BI.BUSY_SECONDS:
            self.stats["busy"] += 1
            await ws.close(4409, "busy")
            return
        c = {"ws": ws, "last_rx": time.time(), "capturing": False, "clock": None, "last_seq": None}
        self.conns[key] = c
        self._log(f"app connected {key[0]} {key[1]} ({str(msg.get('client', ''))[:40]})")
        if old is not None:
            try:
                await old["ws"].close(4410, "replaced")
            except Exception:
                pass
        src = self.sources[key]
        try:
            await ws.send(json.dumps(self._state_msg("ready", self.selector.state(*key))))
            async for m in ws:
                c["last_rx"] = time.time()
                if isinstance(m, (bytes, bytearray)):
                    self._on_frame(key, c, src, bytes(m))
                else:
                    reply = self._on_text(c, m)
                    if reply:
                        await ws.send(reply)
        except Exception as e:
            self._log(f"app connection ended {key}: {type(e).__name__}")
        finally:
            if self.conns.get(key) is c:
                self.conns.pop(key, None)
                src.ring.clear()
                self._log(f"app disconnected {key}; ring cleared")

    def _on_text(self, c, raw):
        try:
            m = json.loads(raw)
        except ValueError:
            m = None
        if not isinstance(m, dict):
            self.stats["bad"] += 1
            return None
        t = m.get("type")
        if t == "capture":
            c["capturing"], c["last_seq"] = True, None
        elif t == "capture_stop":
            c["capturing"] = False
        elif t == "tping" and "c" in m:
            return json.dumps({"type": "tpong", "c": m["c"], "s": time.time() * 1000.0})
        elif t == "clock":
            try:
                c["clock"] = {"offset_ms": float(m["offset_ms"]), "rtt_ms": float(m["rtt_ms"])}
            except (KeyError, TypeError, ValueError):
                self.stats["bad"] += 1
        else:
            self.stats["bad"] += 1

    def _on_frame(self, key, c, src, b):
        st = self.selector.state(*key)
        if not st["accepting"] or not c["capturing"]:
            self.stats["dropped_not_accepting"] += 1
            return
        if len(b) < BI.HDR.size + 2 or (len(b) - BI.HDR.size) % 2 or (len(b) - BI.HDR.size) // 2 > 1600:
            self.stats["bad"] += 1
            return
        seq, c_ms = BI.HDR.unpack_from(b)
        pcm = b[BI.HDR.size:]
        recv_t = time.time()
        dur = (len(pcm) // 2) / FRAME_FORMAT.sample_rate
        cap_t = recv_t - dur
        if c["clock"] is not None:
            est = (c_ms + c["clock"]["offset_ms"]) / 1000.0
            if abs(est - recv_t) < 30.0:
                cap_t = est
        if c["last_seq"] is not None and seq != (c["last_seq"] + 1) & 0xFFFFFFFF:
            self.stats["gaps"] += 1
        c["last_seq"] = seq
        src._push(cap_t, pcm)
        if self.fanout and key[1] == "mic":        # the outbound tap is never routed to the recognizer
            self.fanout.publish(cap_t, pcm)


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "mint":
        ttl = int(argv[1]) if len(argv) > 1 else int(load_cfg()["owned_app_capture"]["ticket_ttl_seconds"])
        print(BI.mint_ticket(ttl, secret_path=SECRET_PATH))
        return 0
    if cmd == "rotate":
        BI.rotate_secret(SECRET_PATH)
        print("owned-app secret rotated; every owned-app ticket is revoked")
        return 0
    if cmd == "status":
        print(STATUS_PATH.read_text() if STATUS_PATH.exists() else "{}")
        return 0
    if cmd == "run":
        ing = OwnedAppIngest()
        ing.start()
        print("owned-app ingest running on port", ing.port, flush=True)
        try:
            while ing.running:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        ing.shutdown()
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
