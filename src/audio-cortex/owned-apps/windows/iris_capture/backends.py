"""Capture backends. Each backend runs its own thread and calls on_block(float32 ndarray [n] or [n, ch], rate, t_first).

  MicBackend        default Windows microphone, WASAPI shared mode (never exclusive), via the `soundcard` package.
  LoopbackBackend   WASAPI loopback of the default render (speaker/headset) device = everything that PLAYS on the PC,
                    which includes Iris's voice from the Grok app and anything else playing. No permission prompt.
  SyntheticBackend  tone/noise generator for tests (no audio hardware).
Nothing is written to disk.
"""
import sys
import threading
import time

import numpy as np


def _com_init():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)   # COINIT_MULTITHREADED; needed per thread for WASAPI
        except Exception:
            pass


class _ThreadBackend:
    kind = "base"

    def __init__(self, on_block, rate=48000, block_ms=20):
        self.on_block, self.rate, self.block = on_block, rate, int(rate * block_ms / 1000)
        self._run = False
        self._th = None
        self.error = None
        self.device_name = None

    def start(self):
        if self._run:
            return
        self._run = True
        self.error = None
        self._th = threading.Thread(target=self._loop_guard, name="cap-" + self.kind, daemon=True)
        self._th.start()

    def stop(self):
        self._run = False
        if self._th:
            self._th.join(3)
        self._th = None

    @property
    def running(self):
        return bool(self._th and self._th.is_alive())

    def _loop_guard(self):
        try:
            self._loop()
        except Exception as e:      # reported in status; the app decides whether to retry
            self.error = f"{type(e).__name__}: {e}"
        finally:
            self._run = False


class _SoundcardBackend(_ThreadBackend):
    def _device(self, sc):
        raise NotImplementedError

    def _loop(self):
        # Import soundcard BEFORE our own COM init: its import-time CoInitializeEx treats S_FALSE ("already initialised")
        # as an error, which surfaced as "RuntimeError: Error 0x100000001" on Drayden's PC (2026-11-27 8:54 PM MST).
        import warnings
        warnings.filterwarnings("ignore", message="data discontinuity")
        import soundcard as sc
        _com_init()
        dev = self._device(sc)
        self.device_name = getattr(dev, "name", str(dev))
        with dev.recorder(samplerate=self.rate, blocksize=self.block) as rec:
            while self._run:
                data = rec.record(numframes=self.block)
                t_first = time.time() - len(data) / self.rate
                if len(data):
                    self.on_block(np.asarray(data, dtype=np.float32), self.rate, t_first)


class MicBackend(_SoundcardBackend):
    kind = "mic"

    def _device(self, sc):
        return sc.default_microphone()


class LoopbackBackend(_SoundcardBackend):
    kind = "outbound"

    def _device(self, sc):
        spk = sc.default_speaker()
        return sc.get_microphone(id=str(spk.name), include_loopback=True)


class SyntheticBackend(_ThreadBackend):
    """Real-time paced synthetic audio: a sine of `freq` Hz at `amp`, optional noise. For tests only."""
    kind = "synthetic"

    def __init__(self, on_block, rate=48000, block_ms=20, freq=440.0, amp=0.3, channels=2, realtime=True,
                 seconds=None):
        super().__init__(on_block, rate, block_ms)
        self.freq, self.amp, self.channels, self.realtime, self.seconds = freq, amp, channels, realtime, seconds
        self.device_name = f"synthetic {freq:.0f} Hz"

    def _loop(self):
        n = 0
        t0 = time.time()
        while self._run:
            if self.seconds is not None and n >= self.seconds * self.rate:
                break
            t = (n + np.arange(self.block)) / self.rate
            x = (self.amp * np.sin(2 * np.pi * self.freq * t)).astype(np.float32)
            if self.channels > 1:
                x = np.repeat(x[:, None], self.channels, axis=1)
            self.on_block(x, self.rate, t0 + n / self.rate)
            n += self.block
            if self.realtime:
                lag = t0 + n / self.rate - time.time()
                if lag > 0:
                    time.sleep(lag)
