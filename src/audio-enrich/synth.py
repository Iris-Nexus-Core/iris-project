"""Synthetic test signals for audio-enrich (no real audio). 16 kHz mono float64."""
import numpy as np

SR = 16000


def pink(n, rng, level_db=-50.0):
    w = rng.standard_normal(n)
    W = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1 / SR)
    f[0] = f[1]
    x = np.fft.irfft(W / np.sqrt(f), n)
    return x / np.sqrt(np.mean(x ** 2)) * 10 ** (level_db / 20)


def hum(n, level_db=-55.0, f0=60.0):
    t = np.arange(n) / SR
    x = np.sin(2 * np.pi * f0 * t) + 0.5 * np.sin(2 * np.pi * 2 * f0 * t) + 0.25 * np.sin(2 * np.pi * 3 * f0 * t)
    return x / np.sqrt(np.mean(x ** 2)) * 10 ** (level_db / 20)


def tone(n, f, level_db=-30.0):
    t = np.arange(n) / SR
    return np.sqrt(2) * 10 ** (level_db / 20) * np.sin(2 * np.pi * f * t)


def _formant_shape(x, formants=((600, 90), (1300, 110), (2500, 160), (3400, 250))):
    n = len(x)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    H = np.zeros_like(f)
    for fc, bw in formants:
        H += 1.0 / (1.0 + ((f - fc) / bw) ** 2)
    H = 0.15 + H
    H *= np.where(f < 80, (f / 80) ** 2, 1.0)
    return np.fft.irfft(X * H, n)


def speech_like(seconds, rng, f0_base=130.0, syll_rate=4.5, level_db=-26.0, duty=0.55, rising=False):
    """Voiced AM/FM signal: harmonic source with a wandering f0 contour, syllable envelopes at ~syll_rate,
    word gaps and phrase pauses, formant shaping, short fricative bursts. Returns (x, truth_speech, truth_f0) per sample."""
    n = int(seconds * SR)
    env = np.zeros(n)
    voiced = np.zeros(n, bool)
    fric = np.zeros(n)
    t = 0.3
    gaps = []
    while t < seconds - 0.5:
        phrase = rng.uniform(1.2, 3.0) * duty / 0.55
        end = min(seconds - 0.3, t + phrase)
        while t < end:
            d = rng.uniform(0.7, 1.3) / syll_rate
            i0, i1 = int(t * SR), int(min(end, t + d) * SR)
            if i1 - i0 > 10:
                env[i0:i1] = np.maximum(env[i0:i1], np.sin(np.linspace(0, np.pi, i1 - i0)) ** 0.7)
                voiced[i0:i1] = True
                if rng.random() < 0.3:
                    k = int(0.04 * SR)
                    fric[max(0, i0 - k):i0] = 1.0
            t += d
            if rng.random() < 0.15:
                g = rng.uniform(0.15, 0.3)
                gaps.append(g)
                t += g
        t += rng.uniform(0.8, 2.0) * 0.55 / duty
    tt = np.arange(n) / SR
    walk = np.cumsum(rng.standard_normal(n // 400 + 2)) * 0.02
    walk = np.interp(tt, np.arange(len(walk)) * 400 / SR, walk)
    walk -= np.mean(walk)
    f0 = f0_base * np.exp(0.12 * np.sin(2 * np.pi * 0.7 * tt) + np.clip(walk, -0.25, 0.25))
    if rising:
        f0 = f0_base * np.exp(np.log(1.5) * (tt / seconds))
    phase = 2 * np.pi * np.cumsum(f0) / SR
    src = np.zeros(n)
    for k in range(1, 40):
        m = (k * f0) < 3800
        src += m * np.sin(k * phase) / k
    v = _formant_shape(src * env)
    v = v / (np.sqrt(np.mean(v[voiced] ** 2)) + 1e-12)
    fr = rng.standard_normal(n) * fric
    FR = np.fft.rfft(fr)
    ff = np.fft.rfftfreq(n, 1 / SR)
    fr = np.fft.irfft(FR * (ff > 3000), n) * 0.3
    x = (v + fr) * 10 ** (level_db / 20)
    truth = env > 0.15
    return x, truth, np.where(voiced, f0, np.nan)


def frame_truth(truth, hop=256, nfft=512):
    nfr = (len(truth) - nfft) // hop + 1
    return np.array([truth[i * hop + nfft // 4: i * hop + 3 * nfft // 4].mean() > 0.5 for i in range(nfr)])
