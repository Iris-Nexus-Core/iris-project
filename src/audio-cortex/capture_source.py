#!/usr/bin/env python3
"""Audio cortex capture-source interface (box side).

Created 2026-11-27, about 5:50 PM MST (America/Phoenix), at Drayden's direction on voice call 7af6abd8.

The audio cortex never talks to a microphone, a browser or a PC script directly. It talks to a CaptureSource: a
named module with start / stop / status / on_frames and ONE declared frame format. Swapping the source (PC pipe,
browser page, a future owned app) changes which class is plugged in and nothing else.

Frame format (the same one the live pipeline already uses, see ai-memory/topics/Audio_Input_Pipeline.md):
    16 kHz, mono, little-endian int16 PCM, 20 ms per frame (320 samples = 640 bytes).
    Callbacks receive (cap_t, pcm): cap_t = capture epoch seconds of the first sample (float), pcm = bytes.
Raw audio exists only in memory. Nothing in this file writes samples to disk.

Sources:
    PcPipeCaptureSource       adapter over the LIVE PC pipe (receiver fan-out 127.0.0.1:18795). Read-only consumer.
    BrowserCaptureSource      browser_ingest.py (box-side ingest for the capture page in web/). Staged, default OFF.
    OwnedAppCaptureSource     stub. The future owned app (clients being drafted separately under owned-apps/) plugs in
                              here; its box-side ingest is not written, and its wire protocol is not yet reconciled
                              with the browser source's protocol v1 (browser_ingest.py).
Exactly one source is active at a time (SourceSelector in browser_ingest.py, config/audio_cortex.json).
"""
from __future__ import annotations

import abc
import json
import socket
import struct
import threading
from dataclasses import dataclass, asdict
from pathlib import Path

FAN_HDR = struct.Struct("<dI")   # float64 capture epoch s, uint32 sample count; then int16 LE samples (same as audio_receiver.Fanout)


@dataclass(frozen=True)
class FrameFormat:
    codec: str = "pcm_s16le"
    sample_rate: int = 16000
    channels: int = 1
    frame_ms: int = 20

    @property
    def samples_per_frame(self) -> int:
        return self.sample_rate * self.frame_ms // 1000

    @property
    def bytes_per_frame(self) -> int:
        return self.samples_per_frame * 2 * self.channels

    def as_dict(self) -> dict:
        d = asdict(self)
        d["samples_per_frame"] = self.samples_per_frame
        return d


FRAME_FORMAT = FrameFormat()


class CaptureSource(abc.ABC):
    """The named module the audio cortex calls."""

    name = "capture_source"
    frame_format = FRAME_FORMAT

    def __init__(self):
        self._subs = []
        self._lock = threading.Lock()

    @abc.abstractmethod
    def start(self) -> None: ...

    @abc.abstractmethod
    def stop(self) -> None: ...

    @abc.abstractmethod
    def status(self) -> dict:
        """Always includes: source, running (bool), capturing (bool), frame_format (dict)."""

    def on_frames(self, cb):
        """Subscribe cb(cap_t: float, pcm: bytes). Returns an unsubscribe function."""
        with self._lock:
            self._subs.append(cb)

        def off():
            with self._lock:
                if cb in self._subs:
                    self._subs.remove(cb)
        return off

    def _emit(self, cap_t, pcm):
        with self._lock:
            subs = list(self._subs)
        for cb in subs:
            try:
                cb(cap_t, pcm)
            except Exception:
                pass   # one bad subscriber never stops capture


class PcPipeCaptureSource(CaptureSource):
    """Read-only adapter over the live PC pipe. It is a CLIENT of the receiver fan-out (127.0.0.1:18795), exactly like
    the recognizer; it never publishes there, never touches the receiver, and a lagging adapter is dropped by the
    fan-out without affecting other clients. Recovery of this source is owned by the PC pipe maintenance system
    (receiver, pc_helper, watchdog); this adapter has no reconnect or restart logic of its own."""

    name = "pc_pipe"

    def __init__(self, host="127.0.0.1", port=18795, status_path="/dev/shm/iris-audio/status.json"):
        super().__init__()
        self.host, self.port, self.status_path = host, port, Path(status_path)
        self._sock = None
        self._thread = None
        self._running = False
        self._frames = 0
        self._last_cap_t = None

    def start(self):
        if self._running:
            return
        self._running = True
        self._sock = socket.create_connection((self.host, self.port), timeout=3)
        self._sock.settimeout(1.0)
        self._thread = threading.Thread(target=self._read, name="pc-pipe-source", daemon=True)
        self._thread.start()

    def _read(self):
        buf = b""
        while self._running:
            try:
                d = self._sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not d:
                break
            buf += d
            while len(buf) >= FAN_HDR.size:
                cap_t, n = FAN_HDR.unpack_from(buf)
                need = FAN_HDR.size + 2 * n
                if len(buf) < need:
                    break
                self._frames += 1
                self._last_cap_t = cap_t
                self._emit(cap_t, buf[FAN_HDR.size:need])
                buf = buf[need:]
        self._running = False

    def stop(self):
        self._running = False
        try:
            if self._sock:
                self._sock.close()
        except OSError:
            pass
        if self._thread:
            self._thread.join(2)

    def status(self):
        try:
            pipe = json.loads(self.status_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pipe = None
        return {"source": self.name, "running": self._running, "capturing": self._frames > 0 and self._running,
                "frames": self._frames, "last_cap_t": self._last_cap_t, "frame_format": self.frame_format.as_dict(),
                "pipe_status_present": pipe is not None}


class OwnedAppCaptureSource(CaptureSource):
    """Stub for the future owned app. Contract: whatever the app is, its box-side class implements CaptureSource and
    emits FRAME_FORMAT frames to on_frames; the cortex does not change. The app may reuse the browser source's wire
    protocol v1 (browser_ingest.py docstring) or define its own; owned-apps/ currently drafts its own, unreconciled.
    Not implemented; selecting it as the active source is refused by SourceSelector."""

    name = "owned_app"

    def start(self):
        raise NotImplementedError("OwnedAppCaptureSource: the owned app does not exist yet")

    def stop(self):
        pass

    def status(self):
        return {"source": self.name, "running": False, "capturing": False, "implemented": False,
                "frame_format": self.frame_format.as_dict()}
