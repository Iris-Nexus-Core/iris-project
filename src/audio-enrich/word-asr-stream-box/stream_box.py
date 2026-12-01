#!/usr/bin/env python3
"""Box-side streaming ASR: Nemotron 3.5 via sherpa-onnx (local, CPU, offline model).

Two modes:
  1) Offline timing test: feed a finished recording in 100 ms chunks at real-time
     pace, measure per-word emission lag, RTF, CPU, RAM.
  2) Live: connect to the box receiver's PCM fan-out at 127.0.0.1:18795
     (NOT 8790 — that port is box egress infrastructure), retry until it
     appears, write recognized words with PC-capture-epoch timestamps to
     /dev/shm/iris-audio/words.jsonl (tmpfs, last ~5 minutes). Raw audio
     from the live feed is never written to disk.

Mid-call use was authorized 2026-11-25 12:23 AM MST (call cab8967e);
location moved to the box at 12:31 AM MST.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import sys
import time
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Reuse token/word/lag helpers and the file-test runner from the PC wrapper.
sys.path.insert(0, str(HERE.parent / "pc" / "word-asr-stream"))
import stream_asr  # noqa: E402

MODEL_NAME = "sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11"
DEFAULT_MODEL_DIR = HERE / "models" / MODEL_NAME
DEFAULT_AUDIO = HERE / "test-audio" / "call-2026-11-24-29-you.opus"
DEFAULT_START_S = 1200.0
DEFAULT_DURATION_S = 50.0
DEFAULT_COMPARE = HERE.parent / "pc" / "word-asr" / "test-results" / "file_mode.json"
# PCM fan-out from audio_receiver.py. Never use 8790.
FAN_HOST = "127.0.0.1"
FAN_PORT = 18795
FAN_HDR = struct.Struct("<dI")
SAMPLE_RATE = 16000
WORDS_PATH = Path("/dev/shm/iris-audio/words.jsonl")
PID_PATH = HERE / "live_pcm.pid"
ROLL_SECONDS = 300.0
CONNECT_RETRY_S = 0.5


def lower_priority() -> str:
    try:
        os.nice(10)
        return "nice+10"
    except Exception as exc:
        return f"error:{exc}"


def create_recognizer(model_dir: Path, num_threads: int, mon: stream_asr.ResourceMonitor):
    return stream_asr.create_recognizer(model_dir, num_threads, mon)


def trim_jsonl(path: Path, now: float, roll_s: float = ROLL_SECONDS) -> None:
    """Keep only the last roll_s seconds of records. File lives on tmpfs."""
    if not path.exists():
        return
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return
    keep = []
    cutoff = now - roll_s
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = rec.get("box_unix_s") or rec.get("unix_s") or 0.0
        if ts >= cutoff:
            keep.append(line)
    path.write_text(("\n".join(keep) + ("\n" if keep else "")), encoding="utf-8")


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("fan-out socket closed")
        buf.extend(chunk)
    return bytes(buf)


def connect_fanout(host: str, port: int, log=print) -> socket.socket:
    """Retry TCP connect until the fan-out appears. Never targets 8790."""
    if port == 8790:
        raise SystemExit("refusing to connect to port 8790 (box egress infrastructure)")
    attempt = 0
    while True:
        attempt += 1
        try:
            sock = socket.create_connection((host, port), timeout=2.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            log(f"connected to PCM fan-out {host}:{port} on attempt {attempt}")
            return sock
        except OSError as exc:
            if attempt == 1 or attempt % 10 == 0:
                log(f"waiting for PCM fan-out at {host}:{port} (attempt {attempt}: {exc})")
            time.sleep(CONNECT_RETRY_S)


def live_pcm_loop(recognizer, language: str, mon: stream_asr.ResourceMonitor, words_path: Path,
                  host: str = FAN_HOST, port: int = FAN_PORT) -> None:
    import numpy as np

    if port == 8790:
        raise SystemExit("refusing to connect to port 8790 (box egress infrastructure)")

    words_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path = PID_PATH
    pid_path.write_text(str(os.getpid()), encoding="utf-8")
    log = lambda *a, **k: print(*a, **k, flush=True)
    log(f"live PCM client starting pid={os.getpid()} -> {words_path} (no raw audio on disk)")

    def new_stream():
        stream = recognizer.create_stream()
        if language:
            stream.set_option("language", language)
        return stream

    stream = new_stream()
    tracker = stream_asr.EmissionTracker()
    origin_epoch = None
    last_text = ""
    last_trim = 0.0
    seen = 0
    wall0 = time.time()
    # Map capture-epoch time of the current utterance origin, and box arrival
    # time of each packet so lag does not depend on PC/box clock offset.
    arrival_of_origin = None  # box time when the first sample of this utterance arrived

    sock = None
    try:
        while True:
            if sock is None:
                sock = connect_fanout(host, port, log=log)
                sock.settimeout(2.0)
                # New connection: start a fresh utterance so timestamps stay coherent.
                stream = new_stream()
                tracker = stream_asr.EmissionTracker()
                origin_epoch = None
                arrival_of_origin = None
                last_text = ""
            mon.sample()
            try:
                hdr = recv_exact(sock, FAN_HDR.size)
            except socket.timeout:
                continue
            except (ConnectionError, OSError) as exc:
                log(f"fan-out disconnected ({exc}); reconnecting to {host}:{port}")
                try:
                    sock.close()
                except OSError:
                    pass
                sock = None
                time.sleep(CONNECT_RETRY_S)
                continue
            cap_t, n_samples = FAN_HDR.unpack(hdr)
            if n_samples == 0:
                continue
            if n_samples > SAMPLE_RATE * 5:
                raise RuntimeError(f"implausible sample count {n_samples}")
            try:
                payload = recv_exact(sock, n_samples * 2)
            except (ConnectionError, OSError) as exc:
                log(f"fan-out disconnected mid-packet ({exc}); reconnecting to {host}:{port}")
                try:
                    sock.close()
                except OSError:
                    pass
                sock = None
                time.sleep(CONNECT_RETRY_S)
                continue
            # Stay in memory only — never write payload to disk.
            pcm = np.frombuffer(payload, dtype="<i2").astype("float32") / 32768.0
            arrived = time.time()
            if origin_epoch is None:
                origin_epoch = float(cap_t)
                arrival_of_origin = arrived
            stream.accept_waveform(SAMPLE_RATE, pcm)
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
            result = recognizer.get_result_all(stream)
            text = (result.text or "").strip()
            tokens = stream_asr.tokens_from_result(result)
            now = time.time()
            # EmissionTracker uses wall relative to... we pass absolute box unix
            # and then lag = emit - (origin_arrival + word_end).
            tracker.update(tokens, now)
            words = stream_asr.tracker_words_shifted(tracker, tokens, origin_epoch, arrival_of_origin)
            rec = None
            if text != last_text:
                rec = {
                    "kind": "partial",
                    "box_unix_s": now,
                    "text": text,
                    "words": words,
                }
                last_text = text
                seen += 1
                if seen <= 8 or seen % 20 == 0:
                    preview = " ".join(w["word"] for w in words[:12])
                    lags = [w["lag_s"] for w in words if w.get("lag_s") is not None]
                    med = sorted(lags)[len(lags)//2] if lags else None
                    log(f"partial #{seen}  words={len(words)} lag_med={med}  {preview}")
            if recognizer.is_endpoint(stream):
                rec = {
                    "kind": "final",
                    "box_unix_s": now,
                    "text": text,
                    "words": words,
                }
                log(f"FINAL  {text}")
                append_word_record(words_path, rec)
                recognizer.reset(stream)
                if language:
                    stream.set_option("language", language)
                tracker = stream_asr.EmissionTracker()
                origin_epoch = None
                arrival_of_origin = None
                last_text = ""
                rec = None
            elif rec:
                append_word_record(words_path, rec)
            if now - last_trim >= 15.0:
                trim_jsonl(words_path, now)
                last_trim = now
    except KeyboardInterrupt:
        log("live PCM client stopped")
    finally:
        try:
            if pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_path.unlink()
        except OSError:
            pass


def append_word_record(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


# The helper below is also added to stream_asr if missing; defined here as fallback.
def _shift_words_local(tracker, tokens, origin_epoch, arrival_of_origin):
    words = tracker.word_lags(stream_asr.tokens_to_words(tokens), tokens)
    out = []
    for w in words:
        start_s = w.get("start")
        end_s = w.get("end")
        emit = w.get("emitted_wall_s")
        start_epoch = (origin_epoch + start_s) if (origin_epoch is not None and start_s is not None) else None
        end_epoch = (origin_epoch + end_s) if (origin_epoch is not None and end_s is not None) else None
        lag = None
        if emit is not None and end_s is not None and arrival_of_origin is not None:
            # emit is box unix; audio end arrived at arrival_of_origin + end_s
            lag = round(emit - (arrival_of_origin + end_s), 3)
        out.append({
            "word": w.get("word"),
            "start": round(start_epoch, 3) if start_epoch is not None else None,
            "end": round(end_epoch, 3) if end_epoch is not None else None,
            "lag_s": lag,
        })
    return out


# Attach a stable name used above. If we added it to stream_asr, prefer that.
if not hasattr(stream_asr, "tracker_words_shifted"):
    stream_asr.tracker_words_shifted = _shift_words_local


def run_offline_test(args) -> int:
    audio_path = args.audio
    if "call-2026-11-24-30" in str(audio_path) or "call-2026-11-25-01" in str(audio_path):
        print(f"error: refusing live call recording {audio_path}", file=sys.stderr)
        return 2
    if not audio_path.exists():
        print(f"error: test audio missing: {audio_path}", file=sys.stderr)
        return 2
    pri = lower_priority() if not args.no_lower_priority else "unchanged"
    mon = stream_asr.ResourceMonitor()
    mon.sample()
    print(f"loading model from {args.model_dir} (threads={args.cpu_threads}, priority={pri})...", flush=True)
    recognizer, load_s = create_recognizer(args.model_dir, args.cpu_threads, mon)
    print(f"model loaded in {load_s:.2f}s  peak_rss_mb={mon.peak_rss/(1024*1024):.1f}", flush=True)
    print(f"decoding slice start={args.start}s duration={args.duration}s from {audio_path.name}...", flush=True)
    t0 = time.perf_counter()
    audio, sr = stream_asr.load_audio_slice(audio_path, args.start, args.duration)
    decode_s = time.perf_counter() - t0
    print(f"decoded {len(audio)/sr:.2f}s in {decode_s:.2f}s; feeding {args.chunk_ms} ms chunks, realtime={not args.no_realtime}", flush=True)
    result = stream_asr.run_streaming(
        recognizer, audio, sr, args.language, args.chunk_ms,
        realtime=not args.no_realtime, mon=mon,
    )
    n_cores = os.cpu_count() or 1
    metrics = mon.finish(n_cores)
    metrics["load_model_s"] = round(load_s, 3)
    metrics["decode_s"] = round(decode_s, 3)
    compare = None
    if args.compare and Path(args.compare).exists():
        ref = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        compare = stream_asr.align_words(result["words"], ref.get("words") or [])
        compare["reference"] = str(args.compare)
        compare["reference_text_preview"] = (ref.get("text") or "")[:400]
    out = {
        "ok": True,
        "host": "box",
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
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    ls = result["lag_stats"]
    print(f"wrote {args.out}", flush=True)
    print(
        f"words={len(result['words'])} rtf={result['rtf']} "
        f"lag median={ls.get('median_s')} p95={ls.get('p95_s')} max={ls.get('max_s')} "
        f"meets_2s={ls.get('meets_2s_target')} peak_rss_mb={metrics.get('peak_rss_mb')} "
        f"cpu%={metrics.get('process_cpu_percent')} of_all_cores%={metrics.get('percent_of_all_cores')}",
        flush=True,
    )
    if compare:
        print(
            f"vs whisper: wer={compare.get('wer_vs_whisper')} matches={compare.get('matches')} "
            f"median_abs_end_err_s={compare.get('median_abs_end_err_s')}",
            flush=True,
        )
    # Compact summary without the full event log
    summary = {k: out[k] for k in out if k not in ("events", "words")}
    summary["first_15_words"] = result["words"][:15]
    summary["word_count"] = len(result["words"])
    summary_path = args.out.with_name("summary.json")
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {summary_path}", flush=True)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Box streaming ASR (Nemotron). Fan-out port 18795, never 8790.")
    parser.add_argument("--audio", type=Path, default=DEFAULT_AUDIO)
    parser.add_argument("--start", type=float, default=DEFAULT_START_S)
    parser.add_argument("--duration", type=float, default=DEFAULT_DURATION_S)
    parser.add_argument("--out", type=Path, default=HERE / "test-results" / "stream.json")
    parser.add_argument("--compare", type=Path, default=DEFAULT_COMPARE)
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--language", default="en")
    parser.add_argument("--chunk-ms", type=int, default=100)
    parser.add_argument("--cpu-threads", type=int, default=2)
    parser.add_argument("--no-realtime", action="store_true")
    parser.add_argument("--live-pcm", action="store_true", help="Connect to 127.0.0.1:18795 and write words.jsonl")
    parser.add_argument("--fan-host", default=FAN_HOST)
    parser.add_argument("--fan-port", type=int, default=FAN_PORT)
    parser.add_argument("--words-jsonl", type=Path, default=WORDS_PATH)
    parser.add_argument("--no-lower-priority", action="store_true")
    args = parser.parse_args(argv)

    if args.fan_port == 8790:
        print("error: refusing port 8790 (box egress infrastructure). Use 18795.", file=sys.stderr)
        return 2
    if not args.model_dir.exists():
        print(f"error: model dir missing: {args.model_dir}", file=sys.stderr)
        return 2

    if args.live_pcm:
        if not args.no_lower_priority:
            lower_priority()
        mon = stream_asr.ResourceMonitor()
        mon.sample()
        print(f"loading model from {args.model_dir}...", flush=True)
        recognizer, load_s = create_recognizer(args.model_dir, args.cpu_threads, mon)
        print(f"model loaded in {load_s:.2f}s  peak_rss_mb={mon.peak_rss/(1024*1024):.1f}", flush=True)
        live_pcm_loop(recognizer, args.language, mon, args.words_jsonl, args.fan_host, args.fan_port)
        return 0

    return run_offline_test(args)


if __name__ == "__main__":
    raise SystemExit(main())
