"""Offline replay of the integrated IrisCapture echo-cancel chain (synthetic voice + delayed, drifting echo).
Drives two real StreamPipes (mic + loopback) with 48 kHz 20 ms blocks and virtual capture times; no devices, no network.
Prints echo reduction, double-talk retention, frame format/timing. Run from owned-apps/:
  /workspace/iris/jobs/audio-enrich/.venv/bin/python tests/aec_chain_replay.py [--seconds 40] [--strength 8 --floor 0.03]"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np

OWNED = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(OWNED / "windows")]
from iris_capture.app import StreamPipe  # noqa: E402

SR = 16000


def voice(seed, n, f_syl=3.7):
    """Speech-like: band-limited noise (200-3400 Hz) gated by a syllable envelope with pauses."""
    r = np.random.RandomState(seed)
    x = r.randn(n)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    X[(f < 200) | (f > 3400)] = 0
    x = np.fft.irfft(X, n)
    t = np.arange(n) / SR
    env = np.clip(np.sin(2 * np.pi * f_syl * t + r.rand() * 6) + 0.2, 0, 1) ** 1.5
    words = (np.sin(2 * np.pi * 0.35 * t + r.rand() * 6) > -0.3).astype(float)     # pauses between phrases
    x = x * env * words
    return (0.25 * x / (np.abs(x).max() + 1e-9)).astype(np.float32)


def run(seconds=40, strength=8.0, floor=0.03, linear=False, verbose=True):
    n = seconds * SR
    bot = voice(1, n)
    me = voice(2, n, f_syl=4.3)
    t = np.arange(n) / SR
    me_gate = ((t >= seconds * 0.35) & (t < seconds * 0.5)) | (t >= seconds * 0.7)         # double-talk, then solo, then both
    bot_gate = (t < seconds * 0.5) | (t >= seconds * 0.6)
    bot = bot * bot_gate
    me = me * me_gate * ~((t >= seconds * 0.5) & (t < seconds * 0.6)) * 0 + me * me_gate
    # echo: delay drifts 0.20 s -> 0.35 s, attenuated 0.5, a few reverb taps
    d = (0.20 + 0.15 * t / seconds) * SR
    idx = np.arange(n) - d
    echo = np.interp(idx, np.arange(n), bot, left=0)
    for tap, g in ((0.012, 0.25), (0.031, 0.12)):
        echo = echo + g * np.interp(idx - tap * SR, np.arange(n), bot, left=0)
    echo *= 0.5
    mic = echo + me + 0.002 * np.random.RandomState(3).randn(n).astype(np.float32)

    cfg = {"echo_cancel": True, "echo_cancel_strength": strength, "echo_cancel_floor": floor, "echo_cancel_linear": linear}
    from iris_capture.aec_stage import AecStage

    class Loop:
        def call_soon_threadsafe(self, fn, *a):
            fn(*a)

    micp, refp = StreamPipe("mic", Loop()), StreamPipe("outbound", Loop())
    got = []
    micp._enqueue = lambda frames: got.extend(frames)
    refp._enqueue = lambda frames: None
    logs = []
    stage = AecStage(cfg, micp.emit_clean, logs.append)
    micp.aec, refp.ref_sink = stage, stage.add_ref
    micp.open = refp.open = True
    base = time.time()
    blk = 960                                              # 20 ms at 48 kHz
    up = lambda a: np.interp(np.arange(len(a) * 3) / 3.0, np.arange(len(a)), a).astype(np.float32)
    n48 = n * 3
    mic48, bot48 = up(mic), up(bot)
    # the loopback is stereo-ish in real life: feed 2 channels to prove the downmix path too
    for i in range(0, n48 - blk, blk):
        tt = base + i / 48000.0
        micp.on_block(mic48[i:i + blk, None], 48000, tt)
        refp.on_block(np.stack([bot48[i:i + blk]] * 2, axis=1), 48000, tt)
        if (i // blk) % 25 == 0:
            time.sleep(0.01)                               # let the worker interleave; still much faster than real time
    t_end = time.time() + 60
    while stage.q and time.time() < t_end:
        time.sleep(0.05)
    time.sleep(0.5)
    stage.stop()

    pcm = np.frombuffer(b"".join(p for _, p in got), "<i2").astype(np.float64) / 32767.0
    cap = np.array([c for c, _ in got])
    res = {"frames": len(got), "expected_frames": int(n / 320), "frame_bytes": {len(p) for _, p in got},
           "cap_dt_ms": (round(float(np.median(np.diff(cap))) * 1000, 3), round(float(np.max(np.abs(np.diff(cap) - 0.02))) * 1000, 3)),
           "first_cap_offset_ms": round((cap[0] - base) * 1000, 1), "stats": stage.stats(), "errors": logs}
    # outputs are timestamped so that out sample k <-> capture time cap[0] + k/SR; compare to the mic input at that time
    off = int(round((cap[0] - base) * SR))
    k = np.arange(len(pcm))
    ref_idx = k + off
    ok = (ref_idx >= 0) & (ref_idx < n)
    mic_a, out_a = mic[ref_idx[ok]].astype(np.float64), pcm[ok]
    tt_a = t[ref_idx[ok]]

    def seg(lo, hi):
        return (tt_a >= lo) & (tt_a < hi)

    def db(a, b):
        return 10 * np.log10((np.mean(a ** 2) + 1e-12) / (np.mean(b ** 2) + 1e-12))

    S = seconds
    s_echo = seg(S * 0.15, S * 0.35)                       # bot only, after the tracker has locked
    res["echo_only_reduction_dB"] = round(db(mic_a[s_echo], out_a[s_echo]), 1)
    me_a = me[ref_idx[ok]].astype(np.float64)
    s_solo = seg(S * 0.6, S * 0.7)
    s_solo = s_solo & (tt_a >= S * 0.6)
    s_me_only = seg(S * 0.7, S * 0.7 + 1e9) & (np.abs(bot[ref_idx[ok]]) < 1e-4)
    # alignment-free retention: best lag-matched correlation between out and his clean voice
    def retention(sel):
        a, b = out_a[sel], me_a[sel]
        best = max(np.corrcoef(np.roll(a, -L), b)[0, 1] for L in range(0, 40, 2))   # resampler/filter lag is ~10 samples
        e = np.sqrt(np.mean(a ** 2) / (np.mean(b ** 2) + 1e-12))
        return round(float(best), 3), round(float(e), 2)
    s_dt = seg(S * 0.35, S * 0.5)
    res["double_talk (corr_with_his_voice, level_vs_clean)"] = retention(s_dt)
    res["his_voice_while_bot_silent (corr, level)"] = retention(seg(S * 0.5, S * 0.6) & (np.abs(me_a) >= 0) ) if False else retention(seg(S * 0.7, S * 0.7 + S * 0.3) & (np.abs(bot[ref_idx[ok]]) < 1e-4))
    res["mic_level_dB_in_double_talk_in_vs_out"] = (round(10 * np.log10(np.mean(mic_a[s_dt] ** 2) + 1e-12), 1), round(10 * np.log10(np.mean(out_a[s_dt] ** 2) + 1e-12), 1))
    from iris_capture.echo_cancel import EchoCanceller   # same module, driven directly as the old sender did (aligned 100 ms)
    ec = EchoCanceller(coup_scale=strength, nlp_floor=floor, linear=linear)
    bo = np.concatenate([ec.process(mic[i:i + 1600], bot[i:i + 1600]) for i in range(0, n - 1600, 1600)]).astype(np.float64)
    sb = (t[:len(bo)] >= S * 0.15) & (t[:len(bo)] < S * 0.35)
    res["standalone_module_echo_only_reduction_dB (reference)"] = round(db(mic[:len(bo)][sb].astype(np.float64), bo[sb]), 1)
    if verbose:
        for kk, vv in res.items():
            print(f"{kk}: {vv}")
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=40)
    ap.add_argument("--strength", type=float, default=8.0)
    ap.add_argument("--floor", type=float, default=0.03)
    ap.add_argument("--linear", action="store_true")
    a = ap.parse_args()
    run(a.seconds, a.strength, a.floor, a.linear)
