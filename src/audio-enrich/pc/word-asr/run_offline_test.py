#!/usr/bin/env python3
"""Offline word-timestamp test on a completed local recording.

Never opens the microphone. Never copies audio off this PC. Skips the
live call stem. Writes JSON (text, timestamps, metrics) only.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# This file lives next to word_asr.py
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import word_asr

LIVE_STEM = "call-2026-11-24-30"
DEFAULT_AUDIO = Path(r"C:\Users\<PC_USER>\GrokBot-CallCapture\audio\call-2026-11-24-29-you.opus")
# Mid-call speech around 18:51 MST on call 29 (call started ~18:07).
DEFAULT_GUESS_START = 44 * 60
TARGET_DURATION = 50.0
RESULTS_DIR = HERE / "test-results"


def pick_window(path: Path, guess: float, duration: float) -> tuple[float, float, float]:
    """Return (start_s, duration_s, rms) for a speech-rich slice."""
    audio, sr = word_asr.load_audio_slice(path, guess, duration)
    r = word_asr.rms(audio)
    if r >= 0.01 and len(audio) >= int(30 * sr):
        return guess, len(audio) / sr, r
    # Probe a few other mid-call offsets (seconds).
    probes = [30 * 60, 20 * 60, 10 * 60, 50 * 60, 5 * 60, 60 * 60, 2 * 60]
    best = (guess, len(audio) / sr if sr else 0.0, r, audio)
    for start in probes:
        a, srate = word_asr.load_audio_slice(path, start, duration)
        rr = word_asr.rms(a)
        if rr > best[2] and len(a) >= int(20 * (srate or word_asr.TARGET_RATE)):
            best = (start, len(a) / srate, rr, a)
    return best[0], best[1], best[2]


def first_words(words, n=15):
    out = []
    for w in words[:n]:
        out.append(
            {
                "word": w.get("word"),
                "start": w.get("start"),
                "end": w.get("end"),
                "probability": w.get("probability"),
            }
        )
    return out


def main() -> int:
    audio = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_AUDIO
    if LIVE_STEM in audio.name:
        print(f"error: refusing to use the live call recording {audio}", file=sys.stderr)
        return 2
    if not audio.exists():
        print(f"error: test audio not found: {audio}", file=sys.stderr)
        return 2

    word_asr.lower_priority()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    summary = {
        "started_at_local": time.strftime("%Y-%m-%d %I:%M:%S %p"),
        "audio_path": str(audio),
        "audio_bytes": audio.stat().st_size,
        "live_call_used": False,
        "microphone_opened": False,
        "cloud": False,
        "model": word_asr.MODEL_NAME,
        "model_path": str(word_asr.DEFAULT_MODEL_SNAPSHOT),
        "model_present": word_asr.DEFAULT_MODEL_SNAPSHOT.exists(),
    }
    if not summary["model_present"]:
        print("error: cached model snapshot is missing", file=sys.stderr)
        return 2

    print("loading model...")
    t0 = time.perf_counter()
    model = word_asr.load_model(word_asr.DEFAULT_MODEL_SNAPSHOT, word_asr.DEFAULT_CPU_THREADS)
    summary["load_model_s"] = round(time.perf_counter() - t0, 3)
    print(f"model loaded in {summary['load_model_s']}s")

    print("picking a 50s speech window (read only, completed call)...")
    start_s, dur_s, window_rms = pick_window(audio, DEFAULT_GUESS_START, TARGET_DURATION)
    summary["window_start_s"] = start_s
    summary["window_duration_s"] = round(dur_s, 3)
    summary["window_rms"] = round(window_rms, 6)
    print(f"window start={start_s}s duration={dur_s:.2f}s rms={window_rms:.4f}")

    audio_arr, sr = word_asr.load_audio_slice(audio, start_s, TARGET_DURATION)
    dur_s = len(audio_arr) / sr
    summary["window_duration_s"] = round(dur_s, 3)
    summary["window_rms"] = round(word_asr.rms(audio_arr), 6)

    # ---- file / batch mode ----
    print("transcribing full window with word_timestamps=True...")
    mon = word_asr.ResourceMonitor()
    t1 = time.perf_counter()
    words, text, info = word_asr.transcribe_array(model, audio_arr)
    mon.sample()
    asr_s = time.perf_counter() - t1
    metrics = mon.finish(word_asr.cpu_core_count())
    metrics.update({"asr_wall_s": round(asr_s, 3), "rtf": round(asr_s / dur_s, 3) if dur_s else None, "info": info})
    file_result = word_asr.build_result(
        audio_path=audio,
        start_s=start_s,
        duration_s=dur_s,
        words=words,
        text=text,
        metrics=metrics,
        extra={
            "cpu_threads": word_asr.DEFAULT_CPU_THREADS,
            "logical_cores": word_asr.cpu_core_count(),
            "mode": "file",
        },
    )
    file_path = RESULTS_DIR / "file_mode.json"
    file_path.write_text(json.dumps(file_result, indent=2, ensure_ascii=False), encoding="utf-8")

    summary["file_mode"] = {
        "result_path": str(file_path),
        "word_count": len(words),
        "first_15_words": first_words(words, 15),
        "text_preview": text[:400],
        "plausibility": file_result["plausibility"],
        "metrics": metrics,
    }
    print(
        f"file mode: words={len(words)} rtf={metrics.get('rtf')} "
        f"wall={metrics.get('asr_wall_s')}s peak_rss_mb={metrics.get('peak_rss_mb')} "
        f"cpu%={metrics.get('process_cpu_percent')} of_all_cores%={metrics.get('percent_of_all_cores')}"
    )

    # ---- chunked / ~2s mode ----
    print("transcribing the same window in 2.0s chunks...")
    mon2 = word_asr.ResourceMonitor()
    t2 = time.perf_counter()
    chunks, chunk_summary = word_asr.transcribe_chunked(model, audio_arr, 2.0, 2.0)
    mon2.sample()
    asr2 = time.perf_counter() - t2
    metrics2 = mon2.finish(word_asr.cpu_core_count())
    metrics2.update(
        {
            "asr_wall_s": round(asr2, 3),
            "rtf": round(asr2 / dur_s, 3) if dur_s else None,
            "chunk_summary": chunk_summary,
        }
    )
    chunk_words = []
    for ch in chunks:
        chunk_words.extend(ch["words"])
    chunk_text = " ".join(ch["text"] for ch in chunks if ch["text"]).strip()
    chunk_result = word_asr.build_result(
        audio_path=audio,
        start_s=start_s,
        duration_s=dur_s,
        words=chunk_words,
        text=chunk_text,
        metrics=metrics2,
        extra={
            "cpu_threads": word_asr.DEFAULT_CPU_THREADS,
            "logical_cores": word_asr.cpu_core_count(),
            "mode": "chunked",
        },
    )
    chunk_result["mode"] = "chunked"
    # Keep the per-chunk text and timings, but drop per-chunk word lists to
    # keep the result file small. Full words are already in result["words"].
    slim_chunks = []
    for ch in chunks:
        slim_chunks.append({k: v for k, v in ch.items() if k != "words"})
    chunk_result["chunks"] = slim_chunks
    chunk_path = RESULTS_DIR / "chunk_mode.json"
    chunk_path.write_text(json.dumps(chunk_result, indent=2, ensure_ascii=False), encoding="utf-8")

    summary["chunk_mode"] = {
        "result_path": str(chunk_path),
        "word_count": len(chunk_words),
        "first_15_words": first_words(chunk_words, 15),
        "text_preview": chunk_text[:400],
        "plausibility": chunk_result["plausibility"],
        "metrics": metrics2,
        "chunk_summary": chunk_summary,
        "latency_note": (
            "median_wall_s is the observed processing time for a 2.0 s chunk "
            "on this CPU with 2 threads, and is the estimate for the 1-2 s lag target."
        ),
    }
    print(
        f"chunk mode: chunks={chunk_summary.get('chunk_count')} "
        f"median_wall={chunk_summary.get('median_wall_s')}s "
        f"p95_wall={chunk_summary.get('p95_wall_s')}s "
        f"mean_rtf={chunk_summary.get('mean_rtf')}"
    )

    summary["finished_at_local"] = time.strftime("%Y-%m-%d %I:%M:%S %p")
    # A compact report that can leave the PC (no audio).
    report_path = RESULTS_DIR / "summary.json"
    report_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
