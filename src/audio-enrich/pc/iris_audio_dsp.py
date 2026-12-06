"""Iris audio enrichment: pure-numpy signal processing (PC side and box tests share this file).

Built 2026-11-24 (about 11:22 PM MST) at Drayden's direction on voice call 8d6121ae.
No model calls, no network, no speech-to-text, no voiceprints / speaker identity, no raw audio stored.

Input: mono float samples at 16 kHz. Output: small JSON-able dicts.
  * "ambient" block (one per block_seconds, default 1 s): room sketch (8 log bands, RMS dB, centroid, flatness,
    rolloff, flux, zcr) averaged over NON-SPEECH frames only, plus the minimum-statistics noise floor per band.
    Speech frames never enter the ambient sketch, so voices do not move the "weather".
  * "speech_segment" (only when speech_enabled=True): prosody of one utterance taken from the speech-enhanced
    (Wiener-masked) stream: pitch (YIN), pitch spread, energy contour, speaking-rate proxy, pauses.
    Numbers only; no words, no audio, no identity.

Separation, in one breath: every 16 ms frame gets a voice-activity decision (energy over an adaptive noise floor,
300-3400 Hz share, spectral flatness, zero-crossing rate, a voicing (YIN periodicity) check, a steadiness veto for
hums/beeps, then onset + hangover
smoothing). The noise floor is learned only from frames judged non-speech (minimum statistics). Speech frames are
cleaned with a Wiener-style mask against that floor and routed to prosody; non-speech frames go to the ambient sketch.
"""
import math
import numpy as np

VERSION = "audio-enrich-dsp 0.1 (2026-11-24)"
SR = 16000
NFFT = 512          # 32 ms
HOP = 256           # 16 ms -> 62.5 frames/s
N_BANDS = 8
BAND_LO, BAND_HI = 60.0, 8000.0
EPS = 1e-12

DEFAULTS = {
    "block_seconds": 1.0,
    "speech_enabled": False,          # privacy: separate toggle, default OFF (anyone in the room is in this stream)
    # VAD
    "vad_snr_db": 6.0,                # frame energy over noise floor (60-8000 Hz) needed
    "vad_speech_band_ratio": 0.25,    # share of energy in 300-3400 Hz (low: close-mic male voices carry a lot below 300)
    "vad_flatness_max": 0.45,         # voiced speech is peaky, noise is flat
    "vad_zcr_max": 0.35,
    "vad_periodicity_max": 0.4,       # YIN aperiodicity of the raw frame below this = voiced (noise and fans are not)
    "vad_steady_corr": 0.995,
    "vad_steady_frames": 30,          # ~0.5 s of an unchanging spectrum before the steadiness veto applies         # log-spectrum correlation with 160 ms ago above this = steady hum/beep -> veto
    "vad_onset_frames": 2,            # raw hits needed in the last 3 frames to switch on
    "vad_hangover_frames": 12,        # ~190 ms kept on after the last hit
    "ambient_preroll_frames": 8,      # ~128 ms (covers an unvoiced consonant before a vowel): frames just before a speech onset are kept out of the ambient sketch
    # noise floor (minimum statistics over non-speech frames)
    "nf_smooth": 0.85,
    "nf_window_frames": 96,           # ~1.5 s minimum-tracking window (8 sub-windows of 12)
    "nf_bias": 1.6,
    "nf_lockout_seconds": 5.0,        # if VAD claims speech this long, let frames into the floor anyway
    # Wiener mask
    "wiener_dd_alpha": 0.96,
    "wiener_gain_floor": 0.1,
    # prosody
    "f0_min_hz": 70.0,
    "f0_max_hz": 400.0,
    "yin_threshold": 0.2,
    "utterance_end_pause_s": 0.8,
    "utterance_max_s": 15.0,
    "pause_min_s": 0.12,
}


def band_edges(n=N_BANDS, lo=BAND_LO, hi=BAND_HI):
    return np.geomspace(lo, hi, n + 1)


def _window():
    # periodic sqrt-Hann: analysis * synthesis = Hann, which overlap-adds to 1 at 50 % hop
    return np.sqrt(0.5 - 0.5 * np.cos(2 * np.pi * np.arange(NFFT) / NFFT))


class Spectral:
    """Fixed per-sample-rate tables."""
    def __init__(self, sr=SR):
        self.sr = sr
        self.win = _window()
        self.win_power = float(np.mean(self.win ** 2))
        self.freqs = np.fft.rfftfreq(NFFT, 1.0 / sr)
        edges = band_edges(hi=min(BAND_HI, sr / 2))
        self.edges = edges
        self.band_idx = [np.where((self.freqs >= edges[i]) & (self.freqs < edges[i + 1] if i < N_BANDS - 1 else self.freqs <= edges[i + 1]))[0]
                         for i in range(N_BANDS)]
        self.full = (self.freqs >= BAND_LO) & (self.freqs <= min(BAND_HI, sr / 2))
        self.speech = (self.freqs >= 300) & (self.freqs <= 3400)
        self.flat_rng = (self.freqs >= 100) & (self.freqs <= min(BAND_HI, sr / 2))


def frame_features(P, frame, sp, prev_mag=None):
    """Per-frame descriptors from power spectrum P (rfft bins) and the windowed time frame."""
    full = P[sp.full]
    tot = float(full.sum()) + EPS
    bands = np.array([P[ix].mean() if len(ix) else 0.0 for ix in sp.band_idx])
    f = sp.freqs[sp.full]
    centroid = float((f * full).sum() / tot)
    c = np.cumsum(full)
    rolloff = float(f[min(len(f) - 1, int(np.searchsorted(c, 0.85 * c[-1])))])
    fr = P[sp.flat_rng] + EPS
    flatness = float(np.exp(np.mean(np.log(fr))) / np.mean(fr))
    sb = float(P[sp.speech].sum() / tot)
    s = np.signbit(frame)
    zcr = float(np.count_nonzero(s[1:] != s[:-1]) / (len(frame) - 1))
    mag = np.sqrt(P)
    if prev_mag is None:
        flux = 0.0
    else:
        flux = float(np.maximum(mag - prev_mag, 0.0).sum() / (mag.sum() + EPS))
    rms = float(np.sqrt(np.mean(frame ** 2) / sp.win_power) + EPS)   # undo the window's power loss -> true dBFS
    return {"P_full": tot, "bands": bands, "centroid": centroid, "rolloff": rolloff, "flatness": flatness,
            "sb_ratio": sb, "zcr": zcr, "flux": flux, "rms": rms, "mag": mag}


def db(x):
    return 10.0 * np.log10(np.maximum(x, EPS))


class NoiseFloor:
    """Minimum statistics (Martin 2001, simplified): smoothed periodogram, minimum over ~1.5 s in sub-windows.
    Fed ONLY with frames the VAD judged non-speech (plus a lockout escape so a room that got louder is learned)."""
    def __init__(self, nbins, cfg):
        self.a = cfg["nf_smooth"]
        self.V = max(1, int(cfg["nf_window_frames"]) // 8)
        self.U = 8
        self.bias = cfg["nf_bias"]
        self.S = None
        self.cur_min = np.full(nbins, np.inf)
        self.subs = []
        self.count = 0
        self.N = None

    def update(self, P):
        self.S = P.copy() if self.S is None else self.a * self.S + (1 - self.a) * P
        self.cur_min = np.minimum(self.cur_min, self.S)
        self.count += 1
        if self.N is None:
            self.N = self.S * self.bias
        if self.count % self.V == 0:
            self.subs.append(self.cur_min)
            self.subs = self.subs[-self.U:]
            self.cur_min = np.full_like(self.cur_min, np.inf)
        m = np.min(np.vstack(self.subs + [self.cur_min]), axis=0) if self.subs else self.cur_min
        self.N = np.where(np.isfinite(m), m * self.bias, self.N)
        return self.N


def yin_f0(x, sr, fmin, fmax, threshold):
    """YIN pitch of one analysis window x (len >= W + tau_max). Returns (f0 Hz or nan, aperiodicity)."""
    tmin = int(sr / fmax)
    tmax = int(sr / fmin)
    W = len(x) - tmax
    if W < tmin * 2:
        return float("nan"), 1.0
    x = x - x.mean()
    e = np.concatenate(([0.0], np.cumsum(x * x)))
    e0 = e[W]
    taus = np.arange(0, tmax + 1)
    etau = e[taus + W] - e[taus]
    n = 1 << int(math.ceil(math.log2(len(x) + W)))
    X = np.fft.rfft(x, n)
    A = np.fft.rfft(x[:W][::-1], n)
    corr = np.fft.irfft(X * A, n)[W - 1: W - 1 + tmax + 1]
    d = e0 + etau - 2 * corr
    d[0] = 0.0
    cs = np.cumsum(d[1:])
    cmnd = np.ones_like(d)
    cmnd[1:] = d[1:] * np.arange(1, len(d)) / np.maximum(cs, EPS)
    seg = cmnd[tmin:tmax + 1]
    below = np.where(seg < threshold)[0]
    if len(below):
        i = below[0]
        while i + 1 < len(seg) and seg[i + 1] < seg[i]:
            i += 1
    else:
        i = int(np.argmin(seg))
        if seg[i] > 0.35:
            return float("nan"), float(seg[i])
    tau = i + tmin
    if 1 <= tau < len(cmnd) - 1:
        a, b, c = cmnd[tau - 1], cmnd[tau], cmnd[tau + 1]
        den = a - 2 * b + c
        shift = 0.5 * (a - c) / den if abs(den) > EPS else 0.0
    else:
        shift = 0.0
    return float(sr / (tau + shift)), float(cmnd[tau])


def _st(f, ref=100.0):
    return 12.0 * np.log2(np.asarray(f) / ref)


def _r(x, n=2):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), n)


class Processor:
    """Streaming processor. push(samples, t_start=None) -> list of output dicts (ambient blocks, speech segments).
    Keeps no audio beyond the current 32 ms frame and a ~45 ms enhanced-signal tail for pitch."""

    def __init__(self, cfg=None, sr=SR, clock0=0.0):
        self.cfg = dict(DEFAULTS)
        self.cfg.update(cfg or {})
        if sr != SR:
            raise ValueError("expects 16 kHz mono (resample on capture)")
        self.sp = Spectral(sr)
        self.sr = sr
        self.t0 = clock0
        self.buf = np.zeros(0)
        self.n_frames = 0
        self.prev_mag = None
        self.nf = NoiseFloor(len(self.sp.freqs), self.cfg)
        self.raw_hist = []
        self.hang = 0
        self.vad_on = False
        self.speech_run = 0
        self.logspec_hist = []
        # Wiener state
        self.G_prev = None
        self.P_prev = None
        # enhanced output overlap-add
        self.ola = np.zeros(NFFT)
        self.enh_tail = np.zeros(0)
        self.tmax = int(sr / self.cfg["f0_min_hz"])
        self.blocks = []
        self._block_reset()
        self.utt = None
        self.silence_run = 0
        self.stats = {"frames": 0, "speech_frames": 0}
        self.delay = []
        self.steady_run = 0
        self.speech_paused = False   # 'Guest's here' switch (plain flag, no voiceprint): pauses the speech layer only

    # ------------------------------------------------------------ block (ambient) aggregation
    def _block_reset(self):
        self.b = {"frames": 0, "ns": 0, "bands": np.zeros(N_BANDS), "rms2": 0.0, "centroid": 0.0, "flat": 0.0,
                  "roll": 0.0, "flux": 0.0, "flux_max": 0.0, "zcr": 0.0, "clip": 0, "naive_bands": np.zeros(N_BANDS),
                  "naive_rms2": 0.0}

    def _block_emit(self, t_end):
        b = self.b
        out = {"type": "ambient", "t": round(t_end, 3), "dur": round(b["frames"] * HOP / self.sr, 3), "frames": b["frames"],
               "nonspeech_frames": b["ns"], "speech_frac": round(1 - b["ns"] / max(1, b["frames"]), 3),
               "clip_frac": round(b["clip"] / max(1, b["frames"]), 4), "speech_paused": bool(self.speech_paused)}
        if b["ns"] >= max(3, int(0.2 * b["frames"])):
            n = b["ns"]
            out["ambient"] = {"rms_db": _r(db(b["rms2"] / n)), "bands_db": [_r(v) for v in db(b["bands"] / n)],
                              "centroid_hz": _r(b["centroid"] / n, 0), "flatness": _r(b["flat"] / n, 3),
                              "rolloff_hz": _r(b["roll"] / n, 0), "flux": _r(b["flux"] / n, 4), "flux_max": _r(b["flux_max"], 4),
                              "zcr": _r(b["zcr"] / n, 4)}
        else:
            out["ambient"] = None   # too little non-speech in this block: baseline holds, nothing invented
        N = self.nf.N
        if N is not None:
            out["noise_floor_db"] = [_r(db(N[ix].mean())) if len(ix) else None for ix in self.sp.band_idx]
        # diagnostic only, for tests: what a naive all-frame sketch would have said (not emitted by the PC script)
        out["_naive_bands_db"] = [_r(v) for v in db(b["naive_bands"] / max(1, b["frames"]))]
        out["_naive_rms_db"] = _r(db(b["naive_rms2"] / max(1, b["frames"])))
        self._block_reset()
        return out

    # ------------------------------------------------------------ VAD
    def _vad(self, F, P):
        N = self.nf.N
        if N is None:
            snr = 0.0
        else:
            snr = float(db(F["P_full"]) - db(N[self.sp.full].sum()))
        ls = db(P[self.sp.full])
        self.logspec_hist.append(ls)
        self.logspec_hist = self.logspec_hist[-11:]
        steady = False
        if len(self.logspec_hist) == 11:
            a, b = self.logspec_hist[0], ls
            a = a - a.mean(); b = b - b.mean()
            corr = float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + EPS))
            self.steady_run = self.steady_run + 1 if corr > self.cfg["vad_steady_corr"] else 0
            steady = self.steady_run >= self.cfg["vad_steady_frames"]   # a held vowel is not vetoed, a beep/hum is
        c = self.cfg
        raw = (snr > c["vad_snr_db"] and F["sb_ratio"] > c["vad_speech_band_ratio"] and F["flatness"] < c["vad_flatness_max"]
               and F["zcr"] < c["vad_zcr_max"] and not steady)
        ap = None
        if raw:
            # voicing check on the raw frame (only computed when everything else already says speech)
            _, ap = yin_f0(F["frame_raw"], self.sr, c["f0_min_hz"], c["f0_max_hz"], c["yin_threshold"])
            raw = ap < c["vad_periodicity_max"]
        self.raw_hist.append(raw)
        self.raw_hist = self.raw_hist[-3:]
        if raw and (self.vad_on or sum(self.raw_hist) >= c["vad_onset_frames"]):
            self.vad_on = True
            self.hang = c["vad_hangover_frames"]
        elif self.vad_on:
            self.hang -= 1
            if self.hang <= 0:
                self.vad_on = False
        return self.vad_on, {"snr": snr, "raw": raw, "steady": steady, "aperiodicity": ap}

    # ------------------------------------------------------------ Wiener enhancement
    def _enhance(self, X, P, speech):
        N = np.maximum(self.nf.N if self.nf.N is not None else P, EPS)
        gamma = P / N
        if self.G_prev is None:
            xi = np.maximum(gamma - 1, 0)
        else:
            a = self.cfg["wiener_dd_alpha"]
            xi = a * (self.G_prev ** 2) * self.P_prev / N + (1 - a) * np.maximum(gamma - 1, 0)
        G = np.maximum(xi / (1 + xi), self.cfg["wiener_gain_floor"])
        self.G_prev, self.P_prev = G, P
        if not speech:
            G = G * 0.0     # speech stream is silent outside speech frames
        y = np.fft.irfft(X * G, NFFT) * self.sp.win
        self.ola += y
        out = self.ola[:HOP].copy()
        self.ola = np.concatenate((self.ola[HOP:], np.zeros(HOP)))
        return out

    # ------------------------------------------------------------ prosody (utterances)
    def _utt_frame(self, t, speech, enh_hop):
        c = self.cfg
        self.enh_tail = np.concatenate((self.enh_tail, enh_hop))[-(self.tmax + 320 + HOP):]
        if not c["speech_enabled"] or self.speech_paused:
            self.utt = None     # paused ('Guest's here'): any utterance in progress is dropped, nothing computed
            return None
        if speech:
            if self.utt is None:
                self.utt = {"t_start": t, "f0": [], "edb": [], "voiced": [], "pauses": [], "pause_run": 0}
            u = self.utt
            if u["pause_run"]:
                if u["pause_run"] * HOP / self.sr >= c["pause_min_s"]:
                    u["pauses"].append(u["pause_run"] * HOP / self.sr)
                u["pause_run"] = 0
            win = self.enh_tail[-(self.tmax + 320):]
            if len(win) >= self.tmax + 320:
                f0, ap = yin_f0(win, self.sr, c["f0_min_hz"], c["f0_max_hz"], c["yin_threshold"])
            else:
                f0, ap = float("nan"), 1.0
            self.last_f0 = f0
            e = float(db(np.mean(enh_hop ** 2)))
            u["f0"].append(f0)
            u["edb"].append(e)
            u["voiced"].append(math.isfinite(f0))
            u["t_last"] = t
            if t - u["t_start"] >= c["utterance_max_s"]:
                return self._utt_close("max_length")
        elif self.utt is not None:
            self.utt["pause_run"] += 1
            if self.utt["pause_run"] * HOP / self.sr >= c["utterance_end_pause_s"]:
                return self._utt_close("pause")
        return None

    def _utt_close(self, why):
        u, self.utt = self.utt, None
        f0 = np.array(u["f0"])
        v = np.isfinite(f0)
        edb = np.array(u["edb"])
        dur = (u["t_last"] - u["t_start"]) + HOP / self.sr
        out = {"type": "speech_segment", "t_start": round(u["t_start"], 3), "t_end": round(u["t_last"] + HOP / self.sr, 3),
               "duration_s": round(dur, 3), "ended_by": why, "frames": int(len(f0)), "voiced_frac": _r(v.mean() if len(v) else 0, 3)}
        if v.sum() >= 5:
            fv = f0[v]
            st = _st(fv)
            tt = np.arange(len(f0))[v] * HOP / self.sr
            slope = float(np.polyfit(tt, st, 1)[0]) if len(tt) > 2 and np.ptp(tt) > 0.1 else 0.0
            out["pitch"] = {"median_hz": _r(np.median(fv), 1), "std_semitones": _r(np.std(st), 2),
                            "range_semitones_p10_p90": _r(np.percentile(st, 90) - np.percentile(st, 10), 2),
                            "slope_semitones_per_s": _r(slope, 2)}
        else:
            out["pitch"] = None
        if len(edb):
            act = edb[np.isfinite(edb) & (edb > -120)]
            k = max(1, len(edb) // 10)
            contour = [_r(np.mean(edb[i:i + k]), 1) for i in range(0, len(edb), k)][:12]
            # speaking-rate proxy: syllable-like energy peaks (>= 3 dB prominence, >= 112 ms apart) per second
            sm = np.convolve(edb, np.ones(3) / 3, mode="same")
            peaks, last = 0, -999
            for i in range(1, len(sm) - 1):
                if sm[i] >= sm[i - 1] and sm[i] > sm[i + 1] and i - last >= 7:
                    lo = min(sm[max(0, i - 8):i].min(initial=sm[i]), sm[i + 1:i + 9].min(initial=sm[i]))
                    if sm[i] - lo >= 3.0:
                        peaks += 1
                        last = i
            out["energy"] = {"mean_db": _r(np.mean(act) if len(act) else None, 1), "std_db": _r(np.std(act) if len(act) else None, 1),
                             "contour_db": contour}
            out["rate_proxy_peaks_per_s"] = _r(peaks / dur if dur > 0 else 0, 2)
        out["pauses"] = {"count": len(u["pauses"]), "mean_s": _r(np.mean(u["pauses"]) if u["pauses"] else 0, 3),
                         "total_s": _r(sum(u["pauses"]), 3)}
        return out

    def _amb_add(self, F):
        b = self.b
        b["ns"] += 1
        b["bands"] += F["bands"]
        b["rms2"] += F["rms"] ** 2
        b["centroid"] += F["centroid"]
        b["flat"] += F["flatness"]
        b["roll"] += F["rolloff"]
        b["flux"] += F["flux"]
        b["flux_max"] = max(b["flux_max"], F["flux"])
        b["zcr"] += F["zcr"]

    # ------------------------------------------------------------ main
    def push(self, x, t_start=None):
        """x: mono float array (-1..1). Returns emitted dicts. t_start: epoch seconds of x[0] (else running clock)."""
        x = np.asarray(x, dtype=np.float64).ravel()
        if t_start is not None and not len(self.buf):
            self.t0 = t_start - self.n_frames * HOP / self.sr
        self.buf = np.concatenate((self.buf, x))
        outs = []
        bs = int(round(self.cfg["block_seconds"] * self.sr / HOP))
        lock_frames = int(self.cfg["nf_lockout_seconds"] * self.sr / HOP)
        while len(self.buf) >= NFFT:
            raw = self.buf[:NFFT]
            frame = raw * self.sp.win
            self.buf = self.buf[HOP:]
            X = np.fft.rfft(frame)
            P = (X.real ** 2 + X.imag ** 2)
            F = frame_features(P, frame, self.sp, self.prev_mag)
            F["frame_raw"] = raw
            self.prev_mag = F["mag"]
            speech, _ = self._vad(F, P)
            self.speech_run = self.speech_run + 1 if speech else 0
            if not speech or self.speech_run > lock_frames or self.nf.N is None:
                self.nf.update(P)
            enh = self._enhance(X, P, speech)
            t = self.t0 + self.n_frames * HOP / self.sr
            self.n_frames += 1
            self.stats["frames"] += 1
            self.stats["speech_frames"] += int(speech)
            b = self.b
            b["frames"] += 1
            b["naive_bands"] += F["bands"]
            b["naive_rms2"] += F["rms"] ** 2
            b["clip"] += int(np.max(np.abs(raw)) >= 0.999)
            # pre-roll guard: a frame reaches the ambient sketch only after `preroll` more frames have passed without
            # speech, so the soft start of a word (before the VAD switches on) never leaks into the weather.
            self.delay.append((F, speech))
            if speech:
                self.delay = [(f, True) for f, _ in self.delay]
            if len(self.delay) > self.cfg["ambient_preroll_frames"]:
                Fd, sd = self.delay.pop(0)
                if not sd:
                    self._amb_add(Fd)
            self.last_f0 = float("nan")
            seg = self._utt_frame(t, speech, enh)
            if seg:
                outs.append(seg)
            if b["frames"] >= bs:
                outs.append(self._block_emit(t + HOP / self.sr))
            if getattr(self, "frame_cb", None):
                self.frame_cb(t, speech, self.last_f0)   # tests/diagnostics only
        return outs

    def flush(self):
        outs = []
        if self.utt is not None and self.cfg["speech_enabled"] and not self.speech_paused:
            outs.append(self._utt_close("flush"))
        return outs


def public(rec):
    """What actually crosses to the box: drops diagnostic keys (leading underscore)."""
    return {k: v for k, v in rec.items() if not k.startswith("_")}
