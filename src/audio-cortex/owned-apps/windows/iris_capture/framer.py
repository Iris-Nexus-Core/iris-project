"""Resample any capture block to 16 kHz mono and cut it into 20 ms int16 frames (320 samples, 640 bytes).
Memory only: nothing here writes samples anywhere."""
import numpy as np

SR = 16000
FRAME = 320  # 20 ms at 16 kHz


def _lowpass_taps(factor, ntaps=63):
    # windowed-sinc low-pass at 0.9 x the new Nyquist
    fc = 0.45 / factor
    n = np.arange(ntaps) - (ntaps - 1) / 2.0
    h = 2 * fc * np.sinc(2 * fc * n) * np.hamming(ntaps)
    return (h / h.sum()).astype(np.float64)


class Resampler:
    """Streaming resampler to 16 kHz. Integer ratios (48k, 32k, 16k) use FIR + decimation with carried state, so block
    edges add no clicks. Other rates (44.1k, 22.05k) use streaming linear interpolation."""

    def __init__(self, in_rate):
        self.in_rate = int(in_rate)
        self.integer = self.in_rate % SR == 0
        if self.integer:
            self.factor = self.in_rate // SR
            self.taps = _lowpass_taps(self.factor) if self.factor > 1 else None
            self.hist = np.zeros(0 if self.taps is None else len(self.taps) - 1)
            self.phase = 0
        else:
            self.step = self.in_rate / SR
            self.pos = 0.0          # position of the next output sample, relative to the start of `self.tail`
            self.tail = np.zeros(1)

    def process(self, x):
        x = np.asarray(x, dtype=np.float64).reshape(-1)
        if self.integer:
            if self.factor == 1:
                return x.astype(np.float32)
            buf = np.concatenate([self.hist, x])
            y = np.convolve(buf, self.taps, mode="valid")      # len = len(x)
            self.hist = buf[-(len(self.taps) - 1):]
            out = y[self.phase::self.factor]
            self.phase = (self.phase - len(y)) % self.factor
            return out.astype(np.float32)
        buf = np.concatenate([self.tail, x])
        idx = np.arange(self.pos, len(buf) - 1, self.step)
        i0 = idx.astype(np.int64)
        frac = idx - i0
        out = buf[i0] * (1 - frac) + buf[i0 + 1] * frac
        nxt = self.pos + len(idx) * self.step
        keep = int(nxt)
        self.tail = buf[keep:]
        self.pos = nxt - keep
        return out.astype(np.float32)


def to_mono(block):
    a = np.asarray(block, dtype=np.float32)
    if a.ndim == 2:
        return a.mean(axis=1)
    return a


class Framer:
    """Accumulates 16 kHz float samples; emits (cap_t, pcm_bytes) per complete 20 ms frame. cap_t is the epoch time of
    the frame's first sample, derived from the capture time of the first block plus the sample count (no drift from
    callback jitter); re-anchored if the clock and the count disagree by more than 200 ms (a device stall)."""

    def __init__(self):
        self.buf = np.zeros(0, dtype=np.float32)
        self.t_anchor = None
        self.n_emitted = 0

    def reset(self):
        self.__init__()

    def push(self, x16k, block_t):
        """x16k: float32 at 16 kHz in [-1, 1]; block_t: epoch seconds of the block's first sample."""
        if self.t_anchor is None:
            self.t_anchor = block_t - len(self.buf) / SR
        else:
            expected = self.t_anchor + (self.n_emitted * FRAME + len(self.buf)) / SR
            if abs(block_t - expected) > 0.2:
                self.t_anchor = block_t - (self.n_emitted * FRAME + len(self.buf)) / SR
        self.buf = np.concatenate([self.buf, np.asarray(x16k, dtype=np.float32)])
        out = []
        while len(self.buf) >= FRAME:
            f = self.buf[:FRAME]
            self.buf = self.buf[FRAME:]
            cap_t = self.t_anchor + self.n_emitted * FRAME / SR
            pcm = (np.clip(f, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
            self.n_emitted += 1
            out.append((cap_t, pcm))
        return out
