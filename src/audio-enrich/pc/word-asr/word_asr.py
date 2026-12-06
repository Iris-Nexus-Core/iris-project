#!/usr/bin/env python3
"""Local word-level speech recognition for the perception system.

Reads an audio file (or a time slice of one), writes JSON word timestamps.
CPU-only, offline, no microphone, no cloud, no metered APIs.

This script is meant to live in its own folder and venv:

    C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\word-asr\\

It must not touch the live capture process, the capture venv, audio-pipe,
or the audio-features folder. It reuses the already-cached faster-whisper
base.en model under IrisCall-Windows\\models and never downloads a model.

Examples:

    .venv\\Scripts\\python.exe word_asr.py INPUT.wav --out words.json
    .venv\\Scripts\\python.exe word_asr.py INPUT.opus --start 2640 --duration 45 --out words.json
    .venv\\Scripts\\python.exe word_asr.py INPUT.opus --start 2640 --duration 45 --chunk-seconds 2 --out chunks.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

# Force offline Hugging Face / hub access before those libraries are imported.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

DEFAULT_MODEL_SNAPSHOT = Path(
    r"C:\Users\<PC_USER>\IrisCall-Windows\models"
    r"\models--Systran--faster-whisper-base.en"
    r"\snapshots\3d3d5dee26484f91867d81cb899cfcf72b96be6c"
)
TARGET_RATE = 16000
DEFAULT_CPU_THREADS = 2
MODEL_NAME = "faster-whisper-base.en"
COMPUTE_TYPE = "int8"


def lower_priority() -> str:
    """Drop this process to below-normal priority on Windows. Best-effort."""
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
    except Exception as exc:  # pragma: no cover - platform glue
        return f"error:{exc}"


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
            format="fltp",
            layout="mono",
            rate=TARGET_RATE,
        )
        if start_s > 0:
            # Seek in stream time-base just ahead of the window; residual
            # samples before start_s are dropped below.
            try:
                container.seek(int(start_s / stream.time_base), stream=stream)
            except Exception:
                container.seek(int(start_s * av.time_base))

        chunks = []
        end_s = None if duration_s is None else start_s + float(duration_s)
        for frame in container.decode(stream):
            pts = float(frame.pts * stream.time_base) if frame.pts is not None else None
            frame = resampler.resample(frame)
            frames = frame if isinstance(frame, list) else [frame]
            for fr in frames:
                if fr is None:
                    continue
                arr = fr.to_ndarray()
                if arr.ndim == 2:
                    arr = arr[0] if arr.shape[0] <= arr.shape[1] else arr[:, 0]
                arr = np.asarray(arr, dtype="float32").reshape(-1)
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
        # Flush resampler
        flushed = resampler.resample(None)
        frames = flushed if isinstance(flushed, list) else [flushed]
        for fr in frames:
            if fr is None:
                continue
            arr = fr.to_ndarray()
            if arr.ndim == 2:
                arr = arr[0] if arr.shape[0] <= arr.shape[1] else arr[:, 0]
            arr = np.asarray(arr, dtype="float32").reshape(-1)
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

    if not chunks:
        import numpy as np
        audio = np.zeros(0, dtype="float32")
    else:
        import numpy as np
        audio = np.concatenate(chunks)
        if duration_s is not None:
            want = int(round(float(duration_s) * TARGET_RATE))
            if len(audio) > want:
                audio = audio[:want]
    return audio, TARGET_RATE


def rms(audio) -> float:
    import numpy as np
    if audio is None or len(audio) == 0:
        return 0.0
    a = np.asarray(audio, dtype="float32")
    return float(np.sqrt(np.mean(np.square(a))))


def load_model(model_path: Path, cpu_threads: int):
    from faster_whisper import WhisperModel

    if not model_path.exists():
        raise RuntimeError(
            f"Local model snapshot is missing at {model_path}. "
            "Refusing to download. Place or point --model-path at a local copy."
        )
    # Guard against accidental network use even if a caller passes a model name.
    os.environ["HF_HUB_OFFLINE"] = "1"
    model = WhisperModel(
        str(model_path),
        device="cpu",
        compute_type=COMPUTE_TYPE,
        cpu_threads=max(1, int(cpu_threads)),
        num_workers=1,
        local_files_only=True,
    )
    return model


def words_from_segments(segments) -> tuple[list[dict], str]:
    words = []
    texts = []
    for seg in segments:
        if getattr(seg, "text", None):
            texts.append(seg.text.strip())
        seg_words = getattr(seg, "words", None) or []
        for w in seg_words:
            token = (w.word or "").strip()
            if not token:
                continue
            words.append(
                {
                    "word": token,
                    "start": round(float(w.start), 3) if w.start is not None else None,
                    "end": round(float(w.end), 3) if w.end is not None else None,
                    "probability": (
                        round(float(w.probability), 4) if w.probability is not None else None
                    ),
                }
            )
    return words, " ".join(t for t in texts if t).strip()


def plausibility(words: list[dict], duration_s: float) -> dict:
    issues = []
    mono = True
    overlaps = 0
    gaps = []
    last_end = None
    last_start = None
    in_range = 0
    for w in words:
        s, e = w.get("start"), w.get("end")
        if s is None or e is None:
            issues.append(f"missing times for {w.get('word')!r}")
            continue
        if e + 1e-6 < s:
            issues.append(f"end before start for {w.get('word')!r}: {s}-{e}")
        if last_start is not None and s + 1e-6 < last_start:
            mono = False
        if last_end is not None:
            gap = s - last_end
            gaps.append(round(gap, 3))
            if gap < -0.05:
                overlaps += 1
        if 0.0 - 0.25 <= s <= duration_s + 0.25:
            in_range += 1
        last_start, last_end = s, e
    gap_pos = [g for g in gaps if g > 0]
    return {
        "word_count": len(words),
        "monotonic_starts": mono,
        "ends_before_starts": sum(1 for w in words if w.get("start") is not None and w.get("end") is not None and w["end"] + 1e-6 < w["start"]),
        "overlap_count_gt_50ms": overlaps,
        "in_range_count": in_range,
        "mean_gap_s": round(sum(gaps) / len(gaps), 3) if gaps else None,
        "max_gap_s": round(max(gaps), 3) if gaps else None,
        "median_positive_gap_s": (
            round(sorted(gap_pos)[len(gap_pos) // 2], 3) if gap_pos else None
        ),
        "issues": issues[:12],
    }


class ResourceMonitor:
    def __init__(self):
        try:
            import psutil
            self._psutil = psutil
            self._proc = psutil.Process()
            # Prime cpu_percent / cpu_times
            self._proc.cpu_percent(interval=None)
            self._t0 = time.perf_counter()
            self._cpu0 = self._proc.cpu_times()
            self.peak_rss = int(self._proc.memory_info().rss)
            self.samples = 0
        except Exception:
            self._psutil = None
            self._proc = None
            self._t0 = time.perf_counter()
            self._cpu0 = None
            self.peak_rss = None
            self.samples = 0

    def sample(self):
        if not self._proc:
            return
        try:
            rss = int(self._proc.memory_info().rss)
            if self.peak_rss is None or rss > self.peak_rss:
                self.peak_rss = rss
            self.samples += 1
        except Exception:
            pass

    def finish(self, n_cores: int) -> dict:
        wall = time.perf_counter() - self._t0
        cpu_s = None
        proc_pct = None
        of_all_cores_pct = None
        if self._proc and self._cpu0 is not None:
            try:
                now = self._proc.cpu_times()
                cpu_s = (now.user - self._cpu0.user) + (now.system - self._cpu0.system)
                if wall > 0:
                    proc_pct = 100.0 * cpu_s / wall
                    of_all_cores_pct = 100.0 * cpu_s / (wall * max(1, n_cores))
            except Exception:
                pass
        return {
            "wall_s": round(wall, 3),
            "cpu_s": round(cpu_s, 3) if cpu_s is not None else None,
            "process_cpu_percent": round(proc_pct, 1) if proc_pct is not None else None,
            "percent_of_all_cores": round(of_all_cores_pct, 1) if of_all_cores_pct is not None else None,
            "peak_rss_bytes": self.peak_rss,
            "peak_rss_mb": round(self.peak_rss / (1024 * 1024), 1) if self.peak_rss is not None else None,
        }


def transcribe_array(model, audio, language: str = "en"):
    import numpy as np

    audio = np.asarray(audio, dtype="float32")
    segments, info = model.transcribe(
        audio,
        language=language,
        word_timestamps=True,
        vad_filter=False,
        condition_on_previous_text=False,
        beam_size=1,
        best_of=1,
        temperature=0.0,
    )
    # Consume the generator so the work actually runs under our timer.
    words, text = words_from_segments(list(segments))
    info_out = {
        "language": getattr(info, "language", language),
        "duration": getattr(info, "duration", None),
        "duration_after_vad": getattr(info, "duration_after_vad", None),
    }
    return words, text, info_out


def transcribe_chunked(model, audio, chunk_seconds: float, hop_seconds: float | None = None):
    import numpy as np

    audio = np.asarray(audio, dtype="float32")
    chunk_n = max(1, int(round(chunk_seconds * TARGET_RATE)))
    hop_s = hop_seconds if hop_seconds is not None else chunk_seconds
    hop_n = max(1, int(round(hop_s * TARGET_RATE)))
    chunks = []
    idx = 0
    while idx < len(audio):
        piece = audio[idx : idx + chunk_n]
        if len(piece) < int(0.3 * TARGET_RATE) and chunks:
            break
        t0 = time.perf_counter()
        words, text, _info = transcribe_array(model, piece)
        wall = time.perf_counter() - t0
        offset = idx / TARGET_RATE
        dur = len(piece) / TARGET_RATE
        for w in words:
            if w["start"] is not None:
                w["start"] = round(w["start"] + offset, 3)
            if w["end"] is not None:
                w["end"] = round(w["end"] + offset, 3)
        chunks.append(
            {
                "offset_s": round(offset, 3),
                "duration_s": round(dur, 3),
                "wall_s": round(wall, 3),
                "rtf": round(wall / dur, 3) if dur else None,
                "word_count": len(words),
                "text": text,
                "words": words,
            }
        )
        idx += hop_n
        if idx >= len(audio):
            break
    walls = [c["wall_s"] for c in chunks]
    walls_sorted = sorted(walls)
    def pct(p):
        if not walls_sorted:
            return None
        k = min(len(walls_sorted) - 1, max(0, int(round((p / 100) * (len(walls_sorted) - 1)))))
        return walls_sorted[k]
    summary = {
        "chunk_seconds": chunk_seconds,
        "hop_seconds": hop_s,
        "chunk_count": len(chunks),
        "mean_wall_s": round(sum(walls) / len(walls), 3) if walls else None,
        "median_wall_s": round(walls_sorted[len(walls_sorted) // 2], 3) if walls_sorted else None,
        "p95_wall_s": pct(95),
        "max_wall_s": max(walls) if walls else None,
        "mean_rtf": (
            round(sum(c["rtf"] for c in chunks if c["rtf"] is not None) / max(1, len(chunks)), 3)
            if chunks
            else None
        ),
    }
    return chunks, summary


def cpu_core_count() -> int:
    return os.cpu_count() or 4


def build_result(
    *,
    audio_path: Path,
    start_s: float,
    duration_s: float,
    words: list[dict],
    text: str,
    metrics: dict,
    extra: dict | None = None,
) -> dict:
    out = {
        "ok": True,
        "model": MODEL_NAME,
        "compute_type": COMPUTE_TYPE,
        "device": "cpu",
        "model_path": str(DEFAULT_MODEL_SNAPSHOT),
        "audio_path": str(audio_path),
        "start_s": start_s,
        "duration_s": round(duration_s, 3),
        "sample_rate": TARGET_RATE,
        "text": text,
        "words": words,
        "plausibility": plausibility(words, duration_s),
        "metrics": metrics,
        "offline": True,
        "microphone_opened": False,
        "cloud": False,
    }
    if extra:
        out.update(extra)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local word-level ASR (offline, no mic).")
    parser.add_argument("audio", type=Path, help="Local audio file (wav/opus/flac/mp3). Read only.")
    parser.add_argument("--start", type=float, default=0.0, help="Start time in seconds.")
    parser.add_argument("--duration", type=float, default=None, help="Duration in seconds.")
    parser.add_argument("--out", type=Path, default=None, help="Write JSON result here.")
    parser.add_argument("--chunk-seconds", type=float, default=None, help="If set, run chunked mode.")
    parser.add_argument("--hop-seconds", type=float, default=None, help="Chunk hop; default = chunk length.")
    parser.add_argument("--cpu-threads", type=int, default=DEFAULT_CPU_THREADS)
    parser.add_argument(
        "--model-path",
        type=Path,
        default=DEFAULT_MODEL_SNAPSHOT,
        help="Local model snapshot directory. Never a download name.",
    )
    parser.add_argument("--no-lower-priority", action="store_true")
    args = parser.parse_args(argv)

    if not args.audio.exists():
        print(f"error: audio file not found: {args.audio}", file=sys.stderr)
        return 2
    if not args.model_path.exists():
        print(f"error: local model missing: {args.model_path}", file=sys.stderr)
        return 2

    priority = "unchanged"
    if not args.no_lower_priority:
        priority = lower_priority()

    n_cores = cpu_core_count()
    mon = ResourceMonitor()
    t_load0 = time.perf_counter()
    model = load_model(args.model_path, args.cpu_threads)
    mon.sample()
    load_s = time.perf_counter() - t_load0

    t_dec0 = time.perf_counter()
    audio, sr = load_audio_slice(args.audio, args.start, args.duration)
    mon.sample()
    decode_s = time.perf_counter() - t_dec0
    duration_s = len(audio) / float(sr) if sr else 0.0

    extra = {
        "cpu_threads": args.cpu_threads,
        "priority": priority,
        "logical_cores": n_cores,
        "rms": round(rms(audio), 6),
        "load_model_s": round(load_s, 3),
        "decode_s": round(decode_s, 3),
    }

    t_asr0 = time.perf_counter()
    if args.chunk_seconds:
        chunks, summary = transcribe_chunked(
            model, audio, args.chunk_seconds, args.hop_seconds
        )
        mon.sample()
        asr_s = time.perf_counter() - t_asr0
        words = []
        for ch in chunks:
            words.extend(ch["words"])
        text = " ".join(ch["text"] for ch in chunks if ch["text"]).strip()
        metrics = mon.finish(n_cores)
        metrics.update(
            {
                "asr_wall_s": round(asr_s, 3),
                "rtf": round(asr_s / duration_s, 3) if duration_s else None,
                "chunk_summary": summary,
            }
        )
        result = build_result(
            audio_path=args.audio,
            start_s=args.start,
            duration_s=duration_s,
            words=words,
            text=text,
            metrics=metrics,
            extra=extra,
        )
        result["mode"] = "chunked"
        result["chunks"] = chunks
    else:
        words, text, info = transcribe_array(model, audio)
        mon.sample()
        asr_s = time.perf_counter() - t_asr0
        metrics = mon.finish(n_cores)
        metrics.update(
            {
                "asr_wall_s": round(asr_s, 3),
                "rtf": round(asr_s / duration_s, 3) if duration_s else None,
                "info": info,
            }
        )
        result = build_result(
            audio_path=args.audio,
            start_s=args.start,
            duration_s=duration_s,
            words=words,
            text=text,
            metrics=metrics,
            extra=extra,
        )
        result["mode"] = "file"

    text_out = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text_out, encoding="utf-8")
        print(f"wrote {args.out} words={len(result['words'])} rtf={result['metrics'].get('rtf')}")
    else:
        sys.stdout.write(text_out + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
