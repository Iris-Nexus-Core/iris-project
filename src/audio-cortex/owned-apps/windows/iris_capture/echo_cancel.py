"""Bot-voice cancellation for the audio-pipe sender (numpy only, no extra packages).

Removes the Grok Bot playback (the loopback "Bot" track, used as a reference)
from the microphone ("You") track before it leaves the PC:

1. DelayTracker: GCC-PHAT between recent mic and reference audio estimates
   how far the echo trails the reference (it drifts; tonight's capture drifted
   from ~35 ms to ~425 ms over 3 minutes), re-checked every second.
2. EchoCanceller: partitioned-block frequency-domain NLMS adaptive filter
   (256-sample blocks, 12 partitions = 192 ms echo tail) on the delay-aligned
   reference -- OFF by default (linear=False): on tonight's audio it removed ~0 dB
   and cost ~25% of a PC core -- plus a residual-echo suppressor (spectral gain) that stays
   gentle when Drayden talks over the bot (double talk).

No voiceprints, no models, nothing stored. Runs on 100 ms frames; ~16 ms added latency.
"""
from __future__ import annotations

import numpy as np

RATE = 16000


class DelayTracker:
    def __init__(self, max_lag_ms=900, win_s=3.0, every_s=1.0, min_peak=0.035):
        self.max_lag = int(max_lag_ms * RATE / 1000)
        self.win = int(win_s * RATE)
        self.every = int(every_s * RATE)
        self.min_peak = min_peak
        self.mic = np.zeros(0, np.float32)
        self.ref = np.zeros(0, np.float32)
        self.since = 0
        self.delay = None          # samples the echo trails the reference
        self.history = []

    def push(self, mic, ref_raw):
        keep = self.win + self.max_lag
        self.mic = np.concatenate([self.mic, mic])[-keep:]
        self.ref = np.concatenate([self.ref, ref_raw])[-keep:]
        self.since += len(mic)
        if self.since >= self.every and len(self.mic) >= keep:
            self.since = 0
            self._estimate()
        return self.delay

    def _estimate(self):
        r = self.ref
        if np.sqrt(np.mean(r[-self.win:] ** 2)) < 0.004:
            return
        D = 4                                              # decimate to 4 kHz: 16x cheaper FFT
        n4 = (len(r) // D) * D
        r = r[-n4:].reshape(-1, D).mean(axis=1)
        m = self.mic[-n4:].reshape(-1, D).mean(axis=1)
        max_lag = self.max_lag // D
        n = 1 << int(np.ceil(np.log2(len(m) + len(r))))
        G = np.fft.rfft(m, n) * np.conj(np.fft.rfft(r, n))
        G /= np.abs(G) + 1e-9
        c = np.fft.irfft(G, n)[: max_lag + 1]        # only causal lags (echo after ref)
        k4 = int(np.argmax(np.abs(c)))
        peak = float(abs(c[k4]))
        k = k4 * D
        if peak < self.min_peak:
            return
        if self.delay is None or abs(k - self.delay) < 0.25 * RATE or peak > 2 * self.min_peak:
            self.delay = k if self.delay is None else int(round(0.5 * self.delay + 0.5 * k)) if abs(k - self.delay) > 160 else k
            self.history.append((k, peak))


class EchoCanceller:
    def __init__(self, block=256, partitions=12, mu=0.4, pre_ms=48, nlp=True,
                 nlp_strength=2.0, nlp_floor=0.03, reg=0.1, coup_scale=8.0, linear=False):
        self.linear = linear
        self.reg = reg
        self.coup_scale = coup_scale
        self.N = block
        self.P = partitions
        self.mu = mu
        self.pre = int(pre_ms * RATE / 1000)       # filter starts this much before the estimated delay
        self.nlp = nlp
        self.beta = nlp_strength
        self.floor = nlp_floor
        K = block + 1
        self.W = np.zeros((partitions, K), np.complex128)
        self.Xf = np.zeros((partitions, K), np.complex128)
        self.prev_ref = np.zeros(block)
        self.pow = np.full(K, 1e-6)
        self.gain = np.ones(K)
        self.long_pow = 0.0
        self.dpow = np.zeros(K)
        self.coup = np.full(K, 1e-4)     # learned |mic|^2 / |ref|^2 coupling for the suppressor
        self.xs = np.zeros(K)
        self.ds = np.zeros(K)
        self.prev_out_tail = np.zeros(block)
        self.win = np.sqrt(np.hanning(2 * block + 1)[:-1])
        self.mic_buf = np.zeros(0)
        self.ref_buf = np.zeros(0)
        self.tracker = DelayTracker()
        # reference history on the mic timeline, so we can look back by the delay
        self.ref_hist = np.zeros(int(1.2 * RATE))
        self.erle_num = 1e-9
        self.erle_den = 1e-9

    def _block(self, d, x):
        N = self.N
        xf = np.fft.rfft(np.concatenate([self.prev_ref, x]))
        self.prev_ref = x
        self.Xf = np.roll(self.Xf, 1, axis=0)
        self.Xf[0] = xf
        if self.linear:
            Y = np.sum(self.W * self.Xf, axis=0)
            y = np.fft.irfft(Y)[N:]
        else:
            y = np.zeros(N)
        e = d - y
        inst = np.mean(np.abs(self.Xf) ** 2, axis=0)          # power over the whole tail
        self.pow = np.maximum(0.8 * self.pow + 0.2 * inst, inst)
        xe = float(np.dot(x, x))
        if self.linear and xe > 1e-7 * N:           # adapt only when the bot is playing
            dt = float(np.dot(d, d)) > 4.0 * float(np.dot(y, y)) + 1e-4 * N  # crude double-talk guard
            mu = self.mu * (0.15 if dt else 1.0)
            Ef = np.fft.rfft(np.concatenate([np.zeros(N), e]))
            self.long_pow = 0.995 * self.long_pow + 0.005 * float(np.mean(inst))
            dpow = np.abs(np.fft.rfft(np.concatenate([np.zeros(N), d]))) ** 2
            self.dpow = 0.8 * self.dpow + 0.2 * dpow
            denom = self.P * (self.pow + self.reg * self.long_pow + self.dpow) + 1e-4
            g = np.fft.irfft(np.conj(self.Xf) * (Ef / denom), axis=1)   # all partitions at once
            g[:, N:] = 0.0
            self.W += mu * np.fft.rfft(g, axis=1)
        self.erle_num += float(np.dot(d, d))
        self.erle_den += float(np.dot(e, e))
        if not self.nlp:
            return e
        # residual echo suppression in the frequency domain (windowed overlap-add)
        frame = np.concatenate([self.prev_out_tail, e])
        self.prev_out_tail = e
        Ef = np.fft.rfft(frame * self.win)
        Yf = np.fft.rfft(np.concatenate([np.zeros(N), y]) * self.win) if self.linear else 0.0
        # smoothed spectra (about 50 ms) so small timing errors do not matter
        xs_now = np.max(np.abs(self.Xf[:4]) ** 2, axis=0)          # ref energy over the last ~64 ms
        self.xs = 0.6 * self.xs + 0.4 * xs_now
        Df = np.abs(np.fft.rfft(frame * self.win)) ** 2
        self.ds = 0.6 * self.ds + 0.4 * Df
        bot_on = xe > 1e-6 * N
        if bot_on:
            ratio = self.ds / (self.xs + 1e-9)
            # learn coupling slowly; take the lower envelope so Drayden's own voice does not inflate it
            self.coup = np.where(ratio < self.coup, 0.7 * self.coup + 0.3 * ratio, 0.995 * self.coup + 0.005 * ratio)
        echo_est = np.abs(Yf) ** 2 + (self.coup_scale * self.coup * self.xs if bot_on else 0.0)
        g = 1.0 - self.beta * echo_est / (np.abs(Ef) ** 2 + 1e-10)
        g = np.clip(g, self.floor, 1.0)
        self.gain = np.where(g < self.gain, g, 0.6 * self.gain + 0.4 * g)
        out = np.fft.irfft(Ef * self.gain) * self.win
        res = out[:N] + getattr(self, "_ola", np.zeros(N))
        self._ola = out[N:]
        return res

    def process(self, mic, ref_aligned_raw):
        """mic and ref_raw: float32 arrays of equal length, same timeline (ref NOT pre-delayed).
        Returns cleaned mic of the same length (internally ~1 block behind)."""
        mic = np.asarray(mic, np.float64)
        ref = np.asarray(ref_aligned_raw, np.float64)
        delay = self.tracker.push(mic.astype(np.float32), ref.astype(np.float32))
        self.ref_hist = np.concatenate([self.ref_hist, ref])[-len(self.ref_hist):]
        L = len(mic)
        shift = max(0, (delay or 0) - self.pre)
        shift = min(shift, len(self.ref_hist) - L)
        start = len(self.ref_hist) - L - shift
        ref_d = self.ref_hist[start:start + L]
        self.mic_buf = np.concatenate([self.mic_buf, mic])
        self.ref_buf = np.concatenate([self.ref_buf, ref_d])
        out = []
        while len(self.mic_buf) >= self.N:
            d, self.mic_buf = self.mic_buf[: self.N], self.mic_buf[self.N:]
            x, self.ref_buf = self.ref_buf[: self.N], self.ref_buf[self.N:]
            out.append(self._block(d, x))
        if not hasattr(self, "_pending"):
            self._pending = np.zeros(0)
        self._pending = np.concatenate([self._pending] + out)
        if len(self._pending) >= L:
            res, self._pending = self._pending[:L], self._pending[L:]
        else:
            res = np.concatenate([np.zeros(L - len(self._pending)), self._pending])
            self._pending = np.zeros(0)
        return res.astype(np.float32)

    @property
    def delay_ms(self):
        return None if self.tracker.delay is None else self.tracker.delay * 1000.0 / RATE
