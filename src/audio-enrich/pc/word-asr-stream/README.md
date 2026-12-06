# Streaming word-level ASR (sherpa-onnx Nemotron)

Local, offline, CPU-only streaming recognizer for the perception loop's
1–2 second lag target. It reads a local audio file in small chunks (default
100 ms) and writes JSON word timestamps plus per-word emission lag. The
microphone is not opened unless `--live-mic` is passed, and that mode
refuses to run while call capture is still running.

This folder is a **separate install**. It does not use or modify the live
capture process, the capture venv, `audio-pipe`, `audio-features`, or the
faster-whisper `word-asr` folder.

On Drayden's PC the live copy lives at:

```
C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr-stream\
```

The scripts (not the model, not the venv) are mirrored on Iris's computer at
`jobs/audio-enrich/pc/word-asr-stream/`.

## Model

**NVIDIA Nemotron 3.5 ASR Streaming 0.6B INT8, 560 ms package**

- Package: `sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11`
- Downloaded from the official sherpa-onnx release, the same file used on
  the November 18 asr-box / audio-pipe work:
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11.tar.bz2
- Upstream: https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b
- Archive size: 475,271,763 bytes. SHA256
  `c6bf5e0df765f9d5b43bc9e0536d4b4b3e7d40bdf5ecf13e45f134c51c05ae3a`
  (matches the asr-box copy in the November 24 leftovers archive).
- Extracted files used: `encoder.int8.onnx` (657,601,403 bytes),
  `decoder.int8.onnx` (14,978,075 bytes), `joiner.int8.onnx` (9,504,438 bytes),
  `tokens.txt` (131,440 bytes). About 653 MB extracted, plus ~1 GB RAM when
  loaded (measured on the box in November: 960–1022 MB RSS).
- Language is set per stream with `stream.set_option("language", "en")`.
- The model emits **token** timestamps (subwords). `stream_asr.py` merges
  them into words (a leading space starts a new word) and records the lag
  from each word's audio end to the moment that word's last token was first
  emitted.

`tiny` or other models were not used. This is the exact streaming transducer
from the November 18 asr-box.

## Setup

```bat
C:\Users\<PC_USER>\AppData\Local\Programs\Python\Python313\python.exe -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Packages match the asr-box install: `sherpa-onnx==2.0.1`, `numpy==2.5.5`,
plus `av` for opus decoding, `psutil` for metrics, and `sounddevice` only
for the post-hangup live-mic command (not used while a call is up).

The wrapper defaults to **2 CPU threads** and below-normal process priority.

## Offline test (file in, JSON out; no mic)

Uses the same 50-second window as the faster-whisper test on
`call-2026-11-24-29-you.opus`. That window starts at **1200 s** (20 minutes
in), not 2640 s: the 2640 s guess from mid-call 29 was too quiet, and the
whisper result we compare against was measured at 1200 s. The live call
stem `call-2026-11-24-30` is refused.

```bat
C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr-stream\.venv\Scripts\python.exe ^
    C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr-stream\stream_asr.py ^
    --audio C:\Users\<PC_USER>\GrokBot-CallCapture\audio\call-2026-11-24-29-you.opus ^
    --start 1200 --duration 50 --chunk-ms 100 --cpu-threads 2 ^
    --compare C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr\test-results\file_mode.json ^
    --out C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr-stream\test-results\stream.json
```

## Post-hangup live mic (do not run while a call is being captured)

This command is ready, but it was **not started** tonight. `--live-mic`
will refuse if `capture.pid` is still a running process. After hangup, and
after capture has stopped:

```bat
C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr-stream\.venv\Scripts\python.exe ^
    C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr-stream\stream_asr.py ^
    --live-mic --language en --chunk-ms 100 --cpu-threads 2 ^
    --out-jsonl C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr-stream\test-results\live_words.jsonl
```

It writes incremental words as JSON lines. Raw audio stays on the PC. It is
not wired into the live voice loop or the 30 Hz perception feed yet.

## Risks of running it alongside capture

On the November 18 box test, this model used about **1.0 GB of RAM** and
roughly half of one Xeon core at RTF ~0.25. Drayden's PC is a weaker AMD
A8-9600 with 4 cores. Loading this next to capture (which already has
faster-whisper `base.en` in memory) will add about a gigabyte of RAM and
compete for CPU. The 2-thread cap and below-normal priority are there so
capture and the live call keep headroom. If RAM available falls below
500 MB, the script aborts. Do not point this at the live call recording,
and do not start `--live-mic` while capture is running.

## Approval

Drayden approved this install, spoken on voice call 8d6121ae at
12:01 AM MST, November 25, 2026.
