"""Echo-cancel stage for the IrisCapture mic stream (added 2026-11-27 ~9:30 PM MST, Drayden's request).

Wires the old audio-pipe echo_cancel.py (numpy only: GCC-PHAT delay tracking of the speaker-loopback reference, drift
~35-430 ms, then a spectral residual-echo suppressor) into the same position it had in the old pipe: after the mic is
captured and resampled to 16 kHz, BEFORE it is cut into 20 ms frames and sent. The reference is the app's own loopback
("outbound") stream, tapped after its resample, so no extra device is opened.

  mic block -> resample 16k -> AecStage.add_mic -> (100 ms chunks, worker thread) -> EchoCanceller.process -> Framer -> queue
  loopback block -> resample 16k -> AecStage.add_ref (continuous reference timeline)

Config keys (iris_capture_config.json), same names/defaults as the old pipe_config.json:
  echo_cancel          false  master switch (read at app start)
  echo_cancel_strength 8.0    -> EchoCanceller coup_scale (higher = more bot voice removed, more clipping on double-talk)
  echo_cancel_floor    0.03   -> nlp_floor (lower = harder suppression)
  echo_cancel_linear   false  adaptive linear filter on top (about 2x the CPU, little gain on measured audio)
Caveat (known, from the old pipe): the suppressor clips some of Drayden's words when he talks over Iris (double-talk).
Fail-safe: any error in the canceller switches the stage to pass-through and aec is reported false from then on.
Raw audio stays in memory only (a few seconds of rolling buffer). No models, no voiceprints.
"""
import collections
import threading
import time

import numpy as np

SR = 16000
CHUNK = 1600            # 100 ms, the old pipe's frame size
WAIT_S = 0.15           # a mic chunk waits at most this long for the reference covering it
ALGO_LATENCY_S = 448 / SR   # measured: EchoCanceller.process on 1600-sample chunks returns audio exactly 448 samples (28 ms) late; timestamps are corrected


class _Line:
    """Continuous 16 kHz sample line anchored to capture time. Re-anchors (drops history) on a >0.2 s clock jump."""

    def __init__(self, keep_s):
        self.keep = int(keep_s * SR)
        self.buf = np.zeros(0, np.float32)
        self.t0 = None

    def push(self, x, t_block):
        x = np.asarray(x, np.float32)
        if self.t0 is None or abs(t_block - (self.t0 + len(self.buf) / SR)) > 0.2:
            self.buf = np.zeros(0, np.float32)
            self.t0 = t_block
        self.buf = np.concatenate([self.buf, x])
        if len(self.buf) > self.keep:
            drop = len(self.buf) - self.keep
            self.buf = self.buf[drop:]
            self.t0 += drop / SR

    def end_t(self):
        return None if self.t0 is None else self.t0 + len(self.buf) / SR

    def get(self, t_start, n):
        out = np.zeros(n, np.float32)
        if self.t0 is None:
            return out
        i = int(round((t_start - self.t0) * SR))
        a, b = max(0, i), min(len(self.buf), i + n)
        if a < b:
            out[a - i:b - i] = self.buf[a:b]
        return out


class AecStage:
    def __init__(self, cfg, emit, log=None):
        """emit(t_first_sample_epoch, float32_16k) is called from the worker with cleaned audio."""
        from .echo_cancel import EchoCanceller
        self._EC = EchoCanceller
        self.cfg, self.emit, self.log = cfg, emit, (log or (lambda m: None))
        self.lock = threading.Lock()
        self.ref = _Line(8.0)
        self.mic = _Line(2.0)
        self.q = collections.deque()
        self.cv = threading.Condition()
        self.active = True          # False after a canceller error: pass-through, aec reported false
        self.frames = 0
        self.busy_s = 0.0
        self.ref_chunks = 0
        self.alive = True
        self._new_ec()
        self._th = threading.Thread(target=self._run, name="aec", daemon=True)
        self._th.start()

    def _new_ec(self):
        c = self.cfg
        self.ec = self._EC(coup_scale=float(c.get("echo_cancel_strength", 8.0)),
                           nlp_floor=float(c.get("echo_cancel_floor", 0.03)),
                           linear=bool(c.get("echo_cancel_linear", False)))

    # ---- feeds (called from the capture threads) -------------------------------------------------------------------
    def add_ref(self, x16, t_block):
        with self.lock:
            self.ref.push(x16, t_block)
            self.ref_chunks += 1
        with self.cv:
            self.cv.notify()

    def add_mic(self, x16, t_block):
        with self.lock:
            self.mic.push(x16, t_block)
            while len(self.mic.buf) >= CHUNK:
                chunk, t = self.mic.buf[:CHUNK].copy(), self.mic.t0
                self.mic.buf = self.mic.buf[CHUNK:]
                self.mic.t0 += CHUNK / SR
                self.q.append((t, chunk, time.time()))
        with self.cv:
            self.cv.notify()

    def reset(self):
        """Call gate closed / device closed: drop all audio state, fresh canceller on the next open."""
        with self.lock:
            self.ref = _Line(8.0)
            self.mic = _Line(2.0)
            self.q.clear()
            self._new_ec()

    def stop(self):
        self.alive = False
        with self.cv:
            self.cv.notify_all()

    # ---- worker ---------------------------------------------------------------------------------------------------
    def _run(self):
        while self.alive:
            with self.cv:
                while self.alive and not self.q:
                    self.cv.wait(0.5)
                if not self.alive:
                    return
            with self.lock:
                if not self.q:
                    continue
                t, mic, t_in = self.q[0]
                ref_end = self.ref.end_t()
                have = ref_end is not None and ref_end >= t + CHUNK / SR
                if not have and time.time() - t_in < WAIT_S:
                    wait = True
                else:
                    wait = False
                    self.q.popleft()
                    ref = self.ref.get(t, CHUNK)
                    ec = self.ec
            if wait:
                time.sleep(0.01)
                continue
            t0 = time.perf_counter()
            clean, shifted = mic, False
            if self.active:
                try:
                    clean, shifted = ec.process(mic, ref), True
                except Exception as e:      # fail-safe: never lose the mic because of the canceller
                    self.active = False
                    self.log(f"echo cancel error, mic passes through unprocessed: {type(e).__name__}: {e}")
            self.busy_s += time.perf_counter() - t0
            self.frames += 1
            try:
                self.emit(t - (ALGO_LATENCY_S if shifted else 0.0), clean)
            except Exception as e:
                self.log(f"echo cancel emit error: {type(e).__name__}: {e}")

    def stats(self):
        d = self.ec.delay_ms
        return {"on": bool(self.active), "echo_delay_ms": None if d is None else round(d, 1), "chunks": self.frames,
                "cpu_pct_of_core": round(100.0 * self.busy_s / max(self.frames * CHUNK / SR, 1e-9), 1),
                "ref_chunks": self.ref_chunks}
