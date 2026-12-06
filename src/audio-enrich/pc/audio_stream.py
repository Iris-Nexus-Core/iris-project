"""Compressed-audio stream pieces (PC encoder + box decoder + wire format). Needs PyAV (libopus inside).

Built 2026-11-24 (about 11:49 PM MST), voice call 8d6121ae, after Drayden's 11:46 PM MST rule change:
compressed audio (Opus, ~16 kbps, mono 16 kHz, 20 ms frames) may cross from the PC to the box; raw uncompressed audio
still never does. Nothing here writes audio to disk.

Wire format (one WebSocket binary message per 20 ms Opus packet):
  bytes 0-3  seq        uint32 big-endian (gaps = lost/dropped packets)
  bytes 4-7  cap_ms     uint32 big-endian, capture time of the packet's first sample in ms since the session's
                        t0 (t0 = PC epoch seconds, sent once in the JSON "hello" text message)
  bytes 8..  Opus packet (VBR, ~40 bytes at 16 kbps)
Text messages are JSON control: {"type":"hello","t0":..,"sr":16000,"frame_ms":20,"bitrate":16000},
{"type":"paused","guest_here":true} / {"type":"resumed"}, {"type":"ping","t":..}.
"""
import fractions
import json
import struct

import numpy as np

SR = 16000
FRAME = 320          # 20 ms
HDR = struct.Struct(">II")


def pack(seq, cap_ms, payload):
    return HDR.pack(seq & 0xFFFFFFFF, int(cap_ms) & 0xFFFFFFFF) + payload


def unpack(msg):
    seq, cap_ms = HDR.unpack_from(msg, 0)
    return seq, cap_ms, bytes(msg[HDR.size:])


class OpusEncoder:
    """float/int16 mono 16 kHz in (any chunk size) -> list of (cap_time_epoch, opus_bytes) per 20 ms."""

    def __init__(self, bitrate=16000, application="voip"):
        import av
        self.av = av
        c = av.CodecContext.create("libopus", "w")
        c.sample_rate = SR
        c.layout = "mono"
        c.format = "s16"
        c.bit_rate = int(bitrate)
        c.time_base = fractions.Fraction(1, SR)
        c.options = {"frame_duration": "20", "application": application, "vbr": "on"}
        c.open()
        self.c = c
        self.buf = np.zeros(0, np.int16)
        self.buf_t = None
        self.pts = 0

    def push(self, x, t_start):
        """x: samples (float -1..1 or int16), t_start: epoch seconds of x[0]."""
        x = np.asarray(x)
        if x.dtype != np.int16:
            x = (np.clip(x, -1, 1) * 32767).astype(np.int16)
        if self.buf_t is None or not len(self.buf):
            self.buf_t = t_start - len(self.buf) / SR
        self.buf = np.concatenate((self.buf, x))
        out = []
        while len(self.buf) >= FRAME:
            fr = self.av.AudioFrame.from_ndarray(self.buf[:FRAME].reshape(1, -1), format="s16", layout="mono")
            fr.sample_rate = SR
            fr.pts = self.pts
            t = self.buf_t
            self.pts += FRAME
            self.buf = self.buf[FRAME:]
            self.buf_t += FRAME / SR
            for p in self.c.encode(fr):
                out.append((t, bytes(p)))
        return out

    def reset_clock(self):
        self.buf = np.zeros(0, np.int16)
        self.buf_t = None


class OpusDecoder:
    def __init__(self):
        import av
        self.av = av
        self.d = av.CodecContext.create("libopus", "r")
        self.d.sample_rate = SR
        self.d.layout = "mono"
        self.rs = av.AudioResampler(format="flt", layout="mono", rate=SR)

    def decode(self, payload):
        """-> float32 mono 16 kHz samples."""
        out = []
        for fr in self.d.decode(self.av.Packet(payload)):
            for r in self.rs.resample(fr):
                out.append(r.to_ndarray().reshape(-1))
        return np.concatenate(out).astype(np.float32) if out else np.zeros(0, np.float32)


def hello(t0, bitrate=16000):
    return json.dumps({"type": "hello", "t0": t0, "sr": SR, "frame_ms": 20, "bitrate": bitrate, "codec": "opus"})
