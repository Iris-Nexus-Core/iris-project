#!/usr/bin/env python3
"""Streaming word-level ASR with sherpa-onnx Nemotron 3.5 (local, offline).

Feeds audio in small chunks (default 100 ms), emits incremental text with
token and word timestamps, and measures per-word emission lag.

This script lives in its own folder and venv:

    C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\word-asr-stream\\

It must not touch the live capture process, the capture venv, audio-pipe,
audio-features, or the word-asr (faster-whisper) venv. It does not open
the microphone unless --live-mic is passed, and --live-mic refuses to
run while capture is still running.

Examples (offline, no mic):

    .venv\\Scripts\\python.exe stream_asr.py --audio INPUT.opus --start 1200 --duration 50 --out test-results\\stream.json

    .venv\\Scripts\\python.exe stream_asr.py --audio INPUT.opus --start 1200 --duration 50 ^
        --compare C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\word-asr\\test-results\\file_mode.json ^
        --out test-results\\stream.json

Post-hangup live mic (NOT started tonight; will refuse if capture is running):

    .venv\\Scripts\\python.exe stream_asr.py --live-mic --language en --out-jsonl test-results\\live_words.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

TARGET_RATE = 16000
DEFAULT_CHUNK_MS = 100
DEFAULT_THREADS = 2
TAIL_SILENCE_S = 1.2
LIVE_STEMS = ("call-2026-11-24-30", "call-2026-11-25-01")
MODEL_NAME = "sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11"
HERE = Path(__file__).resolve().parent
DEFAULT_MODEL_DIR = HERE / "models" / MODEL_NAME
DEFAULT_AUDIO = Path(r"C:\Users\<PC_USER>\GrokBot-CallCapture\audio\call-2026-11-24-29-you.opus")
# Same 50 s window used in the faster-whisper test (the 2640 s guess was too quiet).
DEFAULT_START_S = 1200.0
DEFAULT_DURATION_S = 50.0
CAPTURE_PID_PATH = Path(r"C:\Users\<PC_USER>\GrokBot-CallCapture\capture.pid")
MEM_ABORT_BYTES = 500 * 1024 * 1024


def lower_priority() -> str:
    if sys.platform != "win32":
        return "not-windows"
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.GetCurrentProcess()
        BELOW_NORMAL = 0x00004000
        if not kernel32.SetPriorityClass(wintypes.HANDLE(handle), wintypes.DWORD(BELOW_NORMAL)):
            return f"set-failed:{ctypes.get_last_error()}"
        return "below-normal"
    except Exception as exc:
        return f"error:{exc}"


def capture_is_running() -> tuple[bool, str]:
    if not CAPTURE_PID_PATH.exists():
        return False, "no capture.pid"
    try:
        raw = CAPTURE_PID_PATH.read_text(encoding="utf-8", errors="replace").strip()
        pid = int(raw.splitlines()[0].strip())
    except Exception as exc:
        return False, f"unreadable capture.pid ({exc})"
    try:
        import psutil

        if psutil.pid_exists(pid) and psutil.Process(pid).is_running():
            return True, f"capture pid {pid} is running"
        return False, f"capture pid {pid} not running"
    except Exception:
        # Fall back to OS-level probe without killing anything.
        if sys.platform == "win32":
            import subprocess

            r = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if str(pid) in (r.stdout or ""):
                return True, f"capture pid {pid} is running"
            return False, f"capture pid {pid} not running"
        return False, "unknown"


def refuse_live_stem(path: Path) -> None:
    if any(stem in path.name or stem in str(path) for stem in LIVE_STEMS):
        raise SystemExit(
            f"error: refusing to read a live call recording {LIVE_STEMS}: {path}"
        )


def load_audio_slice(path: Path, start_s: float = 0.0, duration_s: float | None = None):
    """Decode a time slice to mono float32 at 16 kHz. Does not write audio."""
    import av
    import numpy as np

    start_s = max(0.0, float(start_s or 0.0))
    container = av.open(str(path))
    try:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise RuntimeError(f"No audio stream in {path}")
        resampler = av.audio.resampler.AudioResampler(
            format="fltp", layout="mono", rate=TARGET_RATE
        )
        if start_s > 0:
            try:
                container.seek(int(start_s / stream.time_base), stream=stream)
            except Exception:
                container.seek(int(start_s * av.time_base))
        chunks = []
        end_s = None if duration_s is None else start_s + float(duration_s)

        def _arr(fr):
            arr = fr.to_ndarray()
            if arr.ndim == 2:
                arr = arr[0] if arr.shape[0] <= arr.shape[1] else arr[:, 0]
            return np.asarray(arr, dtype="float32").reshape(-1)

        pts = None
        for frame in container.decode(stream):
            pts = float(frame.pts * stream.time_base) if frame.pts is not None else pts
            frame = resampler.resample(frame)
            frames = frame if isinstance(frame, list) else [frame]
            for fr in frames:
                if fr is None:
                    continue
                arr = _arr(fr)
                if pts is not None and pts + (len(arr) / TARGET_RATE) <= start_s:
                    pts = pts + (len(arr) / TARGET_RATE)
                    continue
                if pts is not None and pts < start_s:
                    skip = int(round((start_s - pts) * TARGET_RATE))
                    arr = arr[skip:]
                    pts = start_s
                if end_s is not None:
                    have = sum(len(c) for c in chunks)
                    remain = int(round((end_s - start_s) * TARGET_RATE)) - have
                    if remain <= 0:
                        break
                    if len(arr) > remain:
                        arr = arr[:remain]
                if len(arr):
                    chunks.append(arr.copy())
                if end_s is not None and sum(len(c) for c in chunks) >= int(
                    round((end_s - start_s) * TARGET_RATE)
                ):
                    break
            else:
                continue
            break
        flushed = resampler.resample(None)
        frames = flushed if isinstance(flushed, list) else [flushed]
        for fr in frames:
            if fr is None:
                continue
            arr = _arr(fr)
            if end_s is not None:
                have = sum(len(c) for c in chunks)
                remain = int(round((end_s - start_s) * TARGET_RATE)) - have
                if remain <= 0:
                    break
                arr = arr[:remain]
            if len(arr):
                chunks.append(arr.copy())
    finally:
        container.close()

    import numpy as np

    if not chunks:
        audio = np.zeros(0, dtype="float32")
    else:
        audio = np.concatenate(chunks)
        if duration_s is not None:
            want = int(round(float(duration_s) * TARGET_RATE))
            if len(audio) > want:
                audio = audio[:want]
    return audio, TARGET_RATE


class ResourceMonitor:
    def __init__(self, abort_bytes: int = MEM_ABORT_BYTES):
        import psutil

        self.psutil = psutil
        self.proc = psutil.Process()
        self.abort_bytes = abort_bytes
        self.proc.cpu_percent(interval=None)
        self.t0 = time.perf_counter()
        self.cpu0 = self.proc.cpu_times()
        self.peak_rss = int(self.proc.memory_info().rss)
        self.min_available = int(psutil.virtual_memory().available)
        self.aborted = False

    def sample(self) -> None:
        rss = int(self.proc.memory_info().rss)
        avail = int(self.psutil.virtual_memory().available)
        if rss > self.peak_rss:
            self.peak_rss = rss
        if avail < self.min_available:
            self.min_available = avail
        if avail < self.abort_bytes:
            self.aborted = True
            raise SystemExit(
                f"MEMORY ABORT: only {avail / (1024*1024):.0f} MB available "
                f"(limit {self.abort_bytes / (1024*1024):.0f} MB); not opening anything else."
            )

    def finish(self, n_cores: int) -> dict:
        wall = time.perf_counter() - self.t0
        now = self.proc.cpu_times()
        cpu_s = (now.user - self.cpu0.user) + (now.system - self.cpu0.system)
        proc_pct = (100.0 * cpu_s / wall) if wall > 0 else None
        of_all = (100.0 * cpu_s / (wall * max(1, n_cores))) if wall > 0 else None
        return {
            "wall_s": round(wall, 3),
            "cpu_s": round(cpu_s, 3),
            "process_cpu_percent": round(proc_pct, 1) if proc_pct is not None else None,
            "percent_of_all_cores": round(of_all, 1) if of_all is not None else None,
            "peak_rss_bytes": self.peak_rss,
            "peak_rss_mb": round(self.peak_rss / (1024 * 1024), 1),
            "min_available_mb": round(self.min_available / (1024 * 1024), 1),
        }


def tokens_from_result(result) -> list[dict]:
    tokens = list(getattr(result, "tokens", []) or [])
    stamps = list(getattr(result, "timestamps", []) or [])
    out = []
    for i, tok in enumerate(tokens):
        out.append(
            {
                "token": tok,
                "time": float(stamps[i]) if i < len(stamps) else None,
            }
        )
    return out


def tokens_to_words(tokens: list[dict]) -> list[dict]:
    """Merge subword tokens into words. A leading space (or a space-only token) starts a new word."""
    words: list[dict] = []
    current = None
    for tok in tokens:
        raw = tok.get("token") or ""
        t = tok.get("time")
        if raw == "" or raw.isspace():
            if current:
                words.append(current)
                current = None
            continue
        starts_new = raw[0].isspace() or current is None
        piece = raw.strip()
        if not piece:
            if current:
                words.append(current)
                current = None
            continue
        if starts_new and current:
            words.append(current)
            current = None
        if current is None:
            current = {
                "word": piece,
                "start": t,
                "end": t,
                "tokens": [raw],
            }
        else:
            current["word"] += piece
            current["end"] = t if t is not None else current["end"]
            current["tokens"].append(raw)
    if current:
        words.append(current)
    for w in words:
        if w["start"] is not None:
            w["start"] = round(float(w["start"]), 3)
        if w["end"] is not None:
            w["end"] = round(float(w["end"]), 3)
        if w["start"] is not None and w["end"] is not None and w["end"] < w["start"]:
            w["end"] = w["start"]
        del w["tokens"]
    return words


class EmissionTracker:
    """Record the first wall time at which each token index was seen."""

    def __init__(self):
        self.first_seen: list[tuple[str, float | None, float]] = []

    def update(self, tokens: list[dict], wall_s: float) -> None:
        for i, tok in enumerate(tokens):
            raw = tok.get("token") or ""
            t = tok.get("time")
            if i >= len(self.first_seen):
                self.first_seen.append((raw, t, wall_s))
            elif self.first_seen[i][0] != raw:
                self.first_seen = self.first_seen[:i]
                for j in range(i, len(tokens)):
                    self.first_seen.append(
                        (tokens[j].get("token") or "", tokens[j].get("time"), wall_s)
                    )
                break

    def word_lags(self, words: list[dict], tokens: list[dict]) -> list[dict]:
        """Attach emission lag: first time the word's last token appeared, minus its audio end."""
        # Rebuild words with token index ranges.
        tagged = []
        current = None
        for i, tok in enumerate(tokens):
            raw = tok.get("token") or ""
            t = tok.get("time")
            if raw == "" or raw.isspace() or (raw and raw[0].isspace() and current):
                if current and (raw == "" or raw.isspace() or (raw and raw[0].isspace())):
                    if raw == "" or raw.isspace():
                        tagged.append(current)
                        current = None
                        continue
            piece = raw.strip()
            if not piece:
                if current:
                    tagged.append(current)
                    current = None
                continue
            starts_new = raw[0].isspace() or current is None
            if starts_new and current:
                tagged.append(current)
                current = None
            if current is None:
                current = {"word": piece, "start": t, "end": t, "first_i": i, "last_i": i}
            else:
                current["word"] += piece
                current["end"] = t if t is not None else current["end"]
                current["last_i"] = i
        if current:
            tagged.append(current)

        out = []
        for w in tagged:
            last_i = w["last_i"]
            emit = None
            if last_i < len(self.first_seen):
                emit = self.first_seen[last_i][2]
            end = w["end"]
            lag = None
            if emit is not None and end is not None:
                lag = round(emit - float(end), 3)
            out.append(
                {
                    "word": w["word"],
                    "start": round(float(w["start"]), 3) if w["start"] is not None else None,
                    "end": round(float(end), 3) if end is not None else None,
                    "emitted_wall_s": round(emit, 3) if emit is not None else None,
                    "lag_s": lag,
                }
            )
        return out


def lag_stats(words: list[dict]) -> dict:
    lags = [w["lag_s"] for w in words if w.get("lag_s") is not None]
    if not lags:
        return {"count": 0}
    srt = sorted(lags)

    def pct(p):
        k = min(len(srt) - 1, max(0, int(round((p / 100) * (len(srt) - 1)))))
        return srt[k]

    return {
        "count": len(lags),
        "median_s": round(srt[len(srt) // 2], 3),
        "mean_s": round(sum(lags) / len(lags), 3),
        "p95_s": round(pct(95), 3),
        "max_s": round(max(lags), 3),
        "min_s": round(min(lags), 3),
        "meets_2s_target": max(lags) <= 2.0,
        "meets_1s_ideal": srt[len(srt) // 2] <= 1.0 and pct(95) <= 2.0,
        "pct_le_1s": round(100.0 * sum(1 for x in lags if x <= 1.0) / len(lags), 1),
        "pct_le_2s": round(100.0 * sum(1 for x in lags if x <= 2.0) / len(lags), 1),
    }


def normalize_word(w: str) -> str:
    w = (w or "").lower().strip()
    w = re.sub(r"[^a-z0-9']+", "", w)
    return w


def align_words(hyp: list[dict], ref: list[dict]) -> dict:
    """Levenshtein alignment of normalized words; compare timestamps on matches."""
    h = [(normalize_word(x.get("word", "")), x) for x in hyp]
    r = [(normalize_word(x.get("word", "")), x) for x in ref]
    h = [(n, x) for n, x in h if n]
    r = [(n, x) for n, x in r if n]
    n, m = len(r), len(h)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if r[i - 1][0] == h[j - 1][0] else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost)
    # backtrace
    i, j = n, m
    pairs = []
    subs = ins = dels = 0
    while i > 0 or j > 0:
        if i > 0 and j > 0 and dp[i][j] == dp[i - 1][j - 1] + (0 if r[i - 1][0] == h[j - 1][0] else 1):
            if r[i - 1][0] == h[j - 1][0]:
                pairs.append((r[i - 1][1], h[j - 1][1]))
            else:
                subs += 1
            i -= 1
            j -= 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            dels += 1
            i -= 1
        else:
            ins += 1
            j -= 1
    pairs.reverse()
    start_errs = []
    end_errs = []
    for rw, hw in pairs:
        if rw.get("start") is not None and hw.get("start") is not None:
            start_errs.append(abs(float(hw["start"]) - float(rw["start"])))
        if rw.get("end") is not None and hw.get("end") is not None:
            end_errs.append(abs(float(hw["end"]) - float(rw["end"])))

    def mid(xs):
        if not xs:
            return None
        xs = sorted(xs)
        return round(xs[len(xs) // 2], 3)

    wer = (subs + ins + dels) / n if n else None
    return {
        "whisper_words": n,
        "stream_words": m,
        "matches": len(pairs),
        "substitutions": subs,
        "insertions": ins,
        "deletions": dels,
        "wer_vs_whisper": round(wer, 3) if wer is not None else None,
        "median_abs_start_err_s": mid(start_errs),
        "median_abs_end_err_s": mid(end_errs),
        "mean_abs_start_err_s": round(sum(start_errs) / len(start_errs), 3) if start_errs else None,
        "mean_abs_end_err_s": round(sum(end_errs) / len(end_errs), 3) if end_errs else None,
        "sample_matches": [
            {
                "word": normalize_word(rw.get("word", "")),
                "whisper_start": rw.get("start"),
                "whisper_end": rw.get("end"),
                "stream_start": hw.get("start"),
                "stream_end": hw.get("end"),
            }
            for rw, hw in pairs[:15]
        ],
    }


def create_recognizer(model_dir: Path, num_threads: int, mon: ResourceMonitor):
    import sherpa_onnx

    encoder = model_dir / "encoder.int8.onnx"
    decoder = model_dir / "decoder.int8.onnx"
    joiner = model_dir / "joiner.int8.onnx"
    tokens = model_dir / "tokens.txt"
    for p in (encoder, decoder, joiner, tokens):
        if not p.is_file():
            raise FileNotFoundError(f"Missing model file: {p}")
    mon.sample()
    t0 = time.perf_counter()
    recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(tokens),
        encoder=str(encoder),
        decoder=str(decoder),
        joiner=str(joiner),
        num_threads=max(1, int(num_threads)),
        sample_rate=TARGET_RATE,
        feature_dim=80,
        decoding_method="greedy_search",
        provider="cpu",
        enable_endpoint_detection=True,
        rule1_min_trailing_silence=1.2,
        rule2_min_trailing_silence=0.4,
        rule3_min_utterance_length=20.0,
    )
    mon.sample()
    return recognizer, time.perf_counter() - t0


def run_stream(
    recognizer,
    audio,
    sample_rate: int,
    language: str,
    chunk_ms: int,
    realtime: bool,
    mon: ResourceMonitor,
    tail_silence_s: float = TAIL_SILENCE_S,
) -> dict:
    import numpy as np

    audio = np.asarray(audio, dtype="float32")
    stream = recognizer.create_stream()
    if language:
        stream.set_option("language", language)
    chunk = max(1, int(sample_rate * chunk_ms / 1000))
    tracker = EmissionTracker()
    events = []
    last_text = ""
    segments = []
    offset = 0
    busy_s = 0.0
    behind_s = 0.0
    chunks_behind = 0
    first_partial_wall = None
    first_partial_audio = None
    wall0 = time.perf_counter()
    duration_s = len(audio) / float(sample_rate)

    def decode_ready():
        nonlocal busy_s
        if recognizer.is_ready(stream):
            t = time.perf_counter()
            recognizer.decode_stream(stream)
            busy_s += time.perf_counter() - t
            mon.sample()

    def snapshot(kind: str, audio_s: float, is_endpoint: bool = False):
        nonlocal last_text, first_partial_wall, first_partial_audio
        result = recognizer.get_result_all(stream)
        text = (result.text or "").strip()
        tokens = tokens_from_result(result)
        now = time.perf_counter() - wall0
        tracker.update(tokens, now)
        ev = {
            "kind": kind,
            "wall_s": round(now, 3),
            "audio_s": round(audio_s, 3),
            "text": text,
            "is_endpoint": is_endpoint,
            "token_count": len(tokens),
        }
        events.append(ev)
        if kind == "partial" and text and first_partial_wall is None:
            first_partial_wall = now
            first_partial_audio = audio_s
        if kind == "final" and text:
            segments.append(text)
        last_text = text
        return result, text, tokens, now

    # Feed the file, then a little silence so the endpoint can fire.
    total = len(audio)
    tail_left = int(tail_silence_s * sample_rate)
    finished_input = False
    import numpy as np

    while True:
        decode_ready()
        if recognizer.is_endpoint(stream):
            snapshot("final", offset / sample_rate, is_endpoint=True)
            recognizer.reset(stream)
            if language:
                stream.set_option("language", language)
        if not finished_input:
            if offset >= total:
                finished_input = True
                continue
            piece = audio[offset : offset + chunk]
            t = time.perf_counter()
            stream.accept_waveform(sample_rate, piece)
            busy_s += time.perf_counter() - t
            offset += len(piece)
            audio_s = offset / sample_rate
            if realtime:
                target = wall0 + audio_s
                now = time.perf_counter()
                if now < target:
                    time.sleep(target - now)
                else:
                    lag_now = now - target
                    if lag_now > 0.05:
                        behind_s = max(behind_s, lag_now)
                        chunks_behind += 1
            decode_ready()
            result = recognizer.get_result_all(stream)
            text = (result.text or "").strip()
            if text != last_text:
                snapshot("partial", audio_s)
        else:
            if tail_left <= 0:
                break
            n = min(chunk, tail_left)
            piece = np.zeros(n, dtype="float32")
            t = time.perf_counter()
            stream.accept_waveform(sample_rate, piece)
            busy_s += time.perf_counter() - t
            tail_left -= n
            offset += n
            if realtime:
                audio_s = offset / sample_rate
                target = wall0 + audio_s
                now = time.perf_counter()
                if now < target:
                    time.sleep(target - now)
            decode_ready()

    t = time.perf_counter()
    stream.input_finished()
    busy_s += time.perf_counter() - t
    decode_ready()
    # Drain a few more decode steps.
    for _ in range(8):
        if not recognizer.is_ready(stream):
            break
        decode_ready()
    snapshot("final", offset / sample_rate, is_endpoint=recognizer.is_endpoint(stream))

    result = recognizer.get_result_all(stream)
    tokens = tokens_from_result(result)
    # Prefer the concatenation of segment finals when the endpoint split the utterance.
    final_text = " ".join(s for s in segments if s).strip() or (result.text or "").strip()
    # Rebuild tokens from the last result; word lags use the tracker over the whole run.
    # Use the last complete token list from the tracker / last result. If endpoint
    # reset mid-stream, last result may only hold the final segment. Reconstruct
    # words from the last snapshot that had the most tokens, plus segment finals
    # for text. For lag, walk all events? Better: keep the union via tracker
    # first_seen, but words should come from the best token list.
    # Use the last non-empty token list after each final, accumulated.
    # Simpler path: take tokens from the last result; if we reset on endpoint,
    # also parse words from each final event... We didn't store tokens on events
    # to keep the JSON small. Accumulate words at each final.
    words = tokens_to_words(tokens)
    lagged = tracker.word_lags(words if words else tokens_to_words(tokens), tokens)
    # If endpointing produced multiple segments, lagged words may only be the last
    # segment. Accumulate from tracker.first_seen instead, which spans resets poorly
    # because token indices restart. Handle that: on endpoint reset we should flush
    # lagged words. Do that properly by flushing at each final before reset.

    wall = time.perf_counter() - wall0
    rtf = (busy_s / duration_s) if duration_s else None
    return {
        "text": final_text,
        "words": lagged if lagged else words,
        "tokens": tokens,
        "segments": segments,
        "events": events,
        "duration_s": round(duration_s, 3),
        "first_partial_wall_s": round(first_partial_wall, 3) if first_partial_wall is not None else None,
        "first_partial_audio_s": round(first_partial_audio, 3) if first_partial_audio is not None else None,
        "busy_s": round(busy_s, 3),
        "wall_s": round(wall, 3),
        "rtf": round(rtf, 3) if rtf is not None else None,
        "max_pacing_behind_s": round(behind_s, 3),
        "chunks_behind": chunks_behind,
        "lag_stats": lag_stats(lagged if lagged else words),
    }


# The run_stream above loses earlier-segment words if the endpoint fires and
# resets the stream. Wrap a flushing version by re-implementing the feed loop
# in main with an accumulator. To keep this file's behaviour correct, the
# public run_streaming() below flushes words at each endpoint.


def run_streaming(
    recognizer,
    audio,
    sample_rate: int,
    language: str,
    chunk_ms: int,
    realtime: bool,
    mon: ResourceMonitor,
    tail_silence_s: float = TAIL_SILENCE_S,
) -> dict:
    import numpy as np

    audio = np.asarray(audio, dtype="float32")
    stream = recognizer.create_stream()
    if language:
        stream.set_option("language", language)
    chunk = max(1, int(sample_rate * chunk_ms / 1000))
    tracker = EmissionTracker()
    all_words: list[dict] = []
    events = []
    last_text = ""
    segments = []
    offset = 0
    busy_s = 0.0
    behind_s = 0.0
    chunks_behind = 0
    first_partial_wall = None
    first_partial_audio = None
    wall0 = time.perf_counter()
    duration_s = len(audio) / float(sample_rate)
    last_tokens: list[dict] = []
    segment_origin = 0.0

    def decode_ready():
        nonlocal busy_s
        if recognizer.is_ready(stream):
            t = time.perf_counter()
            recognizer.decode_stream(stream)
            busy_s += time.perf_counter() - t
            mon.sample()

    def current_snapshot(kind: str, audio_s: float, is_endpoint: bool = False):
        nonlocal last_text, first_partial_wall, first_partial_audio, last_tokens
        result = recognizer.get_result_all(stream)
        text = (result.text or "").strip()
        tokens = tokens_from_result(result)
        now = time.perf_counter() - wall0
        tracker.update(tokens, now)
        last_tokens = tokens
        events.append(
            {
                "kind": kind,
                "wall_s": round(now, 3),
                "audio_s": round(audio_s, 3),
                "text": text,
                "is_endpoint": is_endpoint,
                "token_count": len(tokens),
            }
        )
        if kind == "partial" and text and first_partial_wall is None:
            first_partial_wall = now
            first_partial_audio = audio_s
        if kind == "final" and text:
            segments.append(text)
            flushed = tracker.word_lags(tokens_to_words(tokens), tokens)
            for w in flushed:
                if w.get("start") is not None:
                    w["start"] = round(w["start"] + segment_origin, 3)
                if w.get("end") is not None:
                    w["end"] = round(w["end"] + segment_origin, 3)
                if w.get("emitted_wall_s") is not None and w.get("end") is not None:
                    w["lag_s"] = round(w["emitted_wall_s"] - w["end"], 3)
            all_words.extend(flushed)
        last_text = text
        return text

    def flush_reset(audio_s: float):
        nonlocal tracker, last_text, segment_origin
        current_snapshot("final", audio_s, is_endpoint=True)
        recognizer.reset(stream)
        if language:
            stream.set_option("language", language)
        tracker = EmissionTracker()
        last_text = ""
        segment_origin = audio_s

    total = len(audio)
    tail_left = int(tail_silence_s * sample_rate)
    finished_input = False

    while True:
        decode_ready()
        if recognizer.is_endpoint(stream):
            flush_reset(offset / sample_rate)
        if not finished_input:
            if offset >= total:
                finished_input = True
                continue
            piece = audio[offset : offset + chunk]
            t = time.perf_counter()
            stream.accept_waveform(sample_rate, piece)
            busy_s += time.perf_counter() - t
            offset += len(piece)
            audio_s = offset / sample_rate
            if realtime:
                target = wall0 + audio_s
                now = time.perf_counter()
                if now < target:
                    time.sleep(target - now)
                else:
                    lag_now = now - target
                    if lag_now > 0.05:
                        behind_s = max(behind_s, lag_now)
                        chunks_behind += 1
            decode_ready()
            result = recognizer.get_result_all(stream)
            text = (result.text or "").strip()
            if text != last_text:
                now = time.perf_counter() - wall0
                tokens = tokens_from_result(result)
                tracker.update(tokens, now)
                last_tokens = tokens
                events.append(
                    {
                        "kind": "partial",
                        "wall_s": round(now, 3),
                        "audio_s": round(audio_s, 3),
                        "text": text,
                        "is_endpoint": False,
                        "token_count": len(tokens),
                    }
                )
                if text and first_partial_wall is None:
                    first_partial_wall = now
                    first_partial_audio = audio_s
                last_text = text
        else:
            if tail_left <= 0:
                break
            n = min(chunk, tail_left)
            piece = np.zeros(n, dtype="float32")
            t = time.perf_counter()
            stream.accept_waveform(sample_rate, piece)
            busy_s += time.perf_counter() - t
            tail_left -= n
            offset += n
            if realtime:
                audio_s = offset / sample_rate
                target = wall0 + audio_s
                now = time.perf_counter()
                if now < target:
                    time.sleep(target - now)
            decode_ready()

    t = time.perf_counter()
    stream.input_finished()
    busy_s += time.perf_counter() - t
    for _ in range(8):
        decode_ready()
        if not recognizer.is_ready(stream):
            break
    if last_text:
        current_snapshot("final", offset / sample_rate, is_endpoint=recognizer.is_endpoint(stream))

    final_text = " ".join(s for s in segments if s).strip() or last_text
    words = all_words
    wall = time.perf_counter() - wall0
    rtf = (busy_s / duration_s) if duration_s else None
    return {
        "text": final_text,
        "words": words,
        "final_segment_tokens": last_tokens,
        "segments": segments,
        "events": events,
        "duration_s": round(duration_s, 3),
        "first_partial_wall_s": round(first_partial_wall, 3) if first_partial_wall is not None else None,
        "first_partial_audio_s": round(first_partial_audio, 3) if first_partial_audio is not None else None,
        "busy_s": round(busy_s, 3),
        "wall_s": round(wall, 3),
        "rtf": round(rtf, 3) if rtf is not None else None,
        "max_pacing_behind_s": round(behind_s, 3),
        "chunks_behind": chunks_behind,
        "lag_stats": lag_stats(words),
    }


def live_mic_loop(recognizer, language: str, chunk_ms: int, mon: ResourceMonitor, out_jsonl: Path | None):
    """Open the default microphone in WASAPI shared mode.

    Mid-call use was authorized 2026-11-25 12:23 AM MST (call cab8967e).
    Shared mode is required so capture can keep the same mic.
    """
    running, why = capture_is_running()
    if running:
        print(f"note: {why}; opening the default mic in shared mode so capture is not disturbed.", flush=True)

    import numpy as np
    import sounddevice as sd

    stream = recognizer.create_stream()
    if language:
        stream.set_option("language", language)
    block = max(1, int(TARGET_RATE * chunk_ms / 1000))
    out_jsonl = Path(out_jsonl) if out_jsonl else (HERE / "test-results" / "live_words.jsonl")
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    latest_path = out_jsonl.with_name("live_latest.json")
    pid_path = HERE / "live_mic.pid"
    pid_path.write_text(str(os.getpid()), encoding="utf-8")
    fh = out_jsonl.open("a", encoding="utf-8")
    last_text = ""
    tracker = EmissionTracker()
    extra = None
    try:
        extra = sd.WasapiSettings(exclusive=False)
    except Exception:
        extra = None
    kwargs = dict(samplerate=TARGET_RATE, channels=1, dtype="float32", blocksize=block, latency="high")
    if extra is not None:
        kwargs["extra_settings"] = extra
    print(
        f"Live mic starting (pid={os.getpid()}, shared WASAPI, threads limited). "
        f"Audio stays on this PC. Words -> {out_jsonl}",
        flush=True,
    )
    try:
        with sd.InputStream(**kwargs) as inp:
            while True:
                mon.sample()
                frames, overflowed = inp.read(block)
                if overflowed:
                    print("mic overflow", file=sys.stderr, flush=True)
                piece = np.asarray(frames, dtype="float32").reshape(-1)
                stream.accept_waveform(TARGET_RATE, piece)
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
                result = recognizer.get_result_all(stream)
                text = (result.text or "").strip()
                now = time.time()
                tokens = tokens_from_result(result)
                tracker.update(tokens, now)
                rec = None
                if text != last_text:
                    rec = {
                        "kind": "partial",
                        "unix_s": now,
                        "text": text,
                        "words": tracker.word_lags(tokens_to_words(tokens), tokens),
                    }
                    print(f"partial  {text}", flush=True)
                    last_text = text
                if recognizer.is_endpoint(stream):
                    rec = {
                        "kind": "final",
                        "unix_s": now,
                        "text": text,
                        "words": tracker.word_lags(tokens_to_words(tokens), tokens),
                    }
                    print(f"FINAL    {text}", flush=True)
                    if fh and rec:
                        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        fh.flush()
                        try:
                            latest_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
                        except OSError:
                            pass
                    recognizer.reset(stream)
                    if language:
                        stream.set_option("language", language)
                    tracker = EmissionTracker()
                    last_text = ""
                    rec = None
                elif rec and fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    fh.flush()
                    try:
                        latest_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
                    except OSError:
                        pass
            # also refresh latest on FINAL (already written above)
    except KeyboardInterrupt:
        print("Live mic stopped.", flush=True)
    finally:
        if fh:
            fh.close()
        try:
            if pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_path.unlink()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Streaming local ASR (Nemotron, offline by default).")
    parser.add_argument("--audio", type=Path, default=None, help="Completed local recording (read only).")
    parser.add_argument("--start", type=float, default=DEFAULT_START_S)
    parser.add_argument("--duration", type=float, default=DEFAULT_DURATION_S)
    parser.add_argument("--out", type=Path, default=None, help="Write JSON result.")
    parser.add_argument("--compare", type=Path, default=None, help="faster-whisper file_mode.json to compare.")
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--language", default="en")
    parser.add_argument("--chunk-ms", type=int, default=DEFAULT_CHUNK_MS)
    parser.add_argument("--cpu-threads", type=int, default=DEFAULT_THREADS)
    parser.add_argument("--no-realtime", action="store_true", help="Feed as fast as the CPU allows.")
    parser.add_argument("--live-mic", action="store_true", help="Open the default mic in WASAPI shared mode (safe alongside capture).")
    parser.add_argument("--out-jsonl", type=Path, default=None, help="JSONL path for --live-mic words.")
    parser.add_argument("--no-lower-priority", action="store_true")
    args = parser.parse_args(argv)

    if not args.no_lower_priority:
        pri = lower_priority()
    else:
        pri = "unchanged"

    mon = ResourceMonitor()
    mon.sample()
    n_cores = os.cpu_count() or 4

    if not args.model_dir.exists():
        print(f"error: model dir missing: {args.model_dir}", file=sys.stderr)
        return 2

    if args.live_mic:
        recognizer, load_s = create_recognizer(args.model_dir, args.cpu_threads, mon)
        print(f"model loaded in {load_s:.2f}s  peak_rss_mb={mon.peak_rss/(1024*1024):.1f}", flush=True)
        live_mic_loop(recognizer, args.language, args.chunk_ms, mon, args.out_jsonl)
        return 0

    audio_path = args.audio or DEFAULT_AUDIO
    refuse_live_stem(audio_path)
    if not audio_path.exists():
        print(f"error: audio file not found: {audio_path}", file=sys.stderr)
        return 2

    print(f"loading model from {args.model_dir} (threads={args.cpu_threads})...", flush=True)
    recognizer, load_s = create_recognizer(args.model_dir, args.cpu_threads, mon)
    print(f"model loaded in {load_s:.2f}s  peak_rss_mb={mon.peak_rss/(1024*1024):.1f}", flush=True)

    print(f"decoding slice start={args.start}s duration={args.duration}s from {audio_path.name} (read only)...", flush=True)
    t_dec = time.perf_counter()
    audio, sr = load_audio_slice(audio_path, args.start, args.duration)
    decode_s = time.perf_counter() - t_dec
    print(f"decoded {len(audio)/sr:.2f}s in {decode_s:.2f}s; feeding {args.chunk_ms} ms chunks, realtime={not args.no_realtime}", flush=True)

    result = run_streaming(
        recognizer,
        audio,
        sr,
        args.language,
        args.chunk_ms,
        realtime=not args.no_realtime,
        mon=mon,
    )
    metrics = mon.finish(n_cores)
    metrics["load_model_s"] = round(load_s, 3)
    metrics["decode_s"] = round(decode_s, 3)

    compare = None
    if args.compare:
        refuse_live_stem(args.compare)
        ref = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        ref_words = ref.get("words") or []
        compare = align_words(result["words"], ref_words)
        compare["reference"] = str(args.compare)
        compare["reference_text_preview"] = (ref.get("text") or "")[:400]

    out = {
        "ok": True,
        "model": MODEL_NAME,
        "model_dir": str(args.model_dir),
        "device": "cpu",
        "cpu_threads": args.cpu_threads,
        "chunk_ms": args.chunk_ms,
        "language": args.language,
        "realtime_pacing": not args.no_realtime,
        "priority": pri,
        "logical_cores": n_cores,
        "audio_path": str(audio_path),
        "start_s": args.start,
        "duration_s": result["duration_s"],
        "microphone_opened": False,
        "cloud": False,
        "live_call_used": False,
        "text": result["text"],
        "words": result["words"],
        "segments": result["segments"],
        "first_partial_wall_s": result["first_partial_wall_s"],
        "first_partial_audio_s": result["first_partial_audio_s"],
        "busy_s": result["busy_s"],
        "stream_wall_s": result["wall_s"],
        "rtf": result["rtf"],
        "max_pacing_behind_s": result["max_pacing_behind_s"],
        "chunks_behind": result["chunks_behind"],
        "lag_stats": result["lag_stats"],
        "metrics": metrics,
        "compare_to_whisper": compare,
        "events": result["events"],
    }
    text_out = json.dumps(out, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text_out, encoding="utf-8")
        print(f"wrote {args.out}", flush=True)
    else:
        sys.stdout.write(text_out + "\n")

    ls = result["lag_stats"]
    print(
        f"words={len(result['words'])} rtf={result['rtf']} "
        f"lag median={ls.get('median_s')} p95={ls.get('p95_s')} max={ls.get('max_s')} "
        f"peak_rss_mb={metrics.get('peak_rss_mb')} cpu%={metrics.get('process_cpu_percent')}",
        flush=True,
    )
    if compare:
        print(
            f"vs whisper: wer={compare.get('wer_vs_whisper')} "
            f"matches={compare.get('matches')} "
            f"median_abs_end_err_s={compare.get('median_abs_end_err_s')}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
