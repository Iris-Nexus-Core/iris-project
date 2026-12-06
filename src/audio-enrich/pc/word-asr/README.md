# Word-level ASR (local, offline)

Lightweight local speech recognizer for the perception system's per-word
acoustic slices. It reads a local audio file and writes JSON word timestamps.

This folder is a **separate install**. It does not use or modify the live
call-capture process, the capture venv, `audio-pipe`, or `audio-features`.

On Drayden's PC the live copy lives at:

```
C:\Users\<PC_USER>\GrokBot-CallCapture\word-asr\
```

The scripts (not the model, not the venv) are mirrored on Iris's computer at
`jobs/audio-enrich/pc/word-asr/`.

## What it is, and what it is not

- Local only. CPU-only. No cloud, no metered API, no network once packages are installed.
- The already-cached `faster-whisper` `base.en` model is loaded from disk with `local_files_only=True`.
- It does **not** open the microphone. Live recognition is not started from this folder.
- Raw audio never leaves the PC. Tests write JSON (text, timestamps, metrics) only.

## Why faster-whisper base.en (not tiny.en, not sherpa-onnx)

The call-capture stack on this PC already uses `faster-whisper` 1.2.1 with
CTranslate2 `int8` on CPU and the English `base.en` snapshot at:

```
C:\Users\<PC_USER>\IrisCall-Windows\models\models--Systran--faster-whisper-base.en\snapshots\3d3d5dee26484f91867d81cb899cfcf72b96be6c
```

That snapshot is about 148 MB and is already on disk, so this install reuses
it and does not download a model. `word_timestamps=True` is a first-class
option in faster-whisper, which is exactly what per-word fingerprints need.

`tiny.en` would be cheaper on the CPU, but it is not cached here and would
have needed a download during a live call. Word-boundary quality is also a
bit worse. The PC is an AMD A8-9600 (4 cores at 3.1 GHz, no CUDA). To leave
headroom for capture, this wrapper defaults to **2 CPU threads** and
below-normal process priority.

`sherpa-onnx` (used on the box for the November 18 audio pipe's Nemotron
path) would be the better *streaming* choice, but it would have needed a new
model download and a different timestamp path. It was left as a later option
if the 1–2 second lag target cannot be met with chunked Whisper.

Capture itself still transcribes with `without_timestamps=True`. This
install does not change that.

## Setup (already done on the PC, 2026-11-24)

```bat
C:\Users\<PC_USER>\AppData\Local\Programs\Python\Python313\python.exe -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Packages are pinned to the versions already working in the (untouched)
IrisCall venv: `faster-whisper==1.2.1`, `ctranslate2==4.9.0`, `av==19.0.2`,
`onnxruntime==1.31.1`, plus `psutil` for CPU/RAM metrics.

## Usage

File in, JSON words out (optional start/duration so a long opus can be sliced
in memory, with no audio written):

```bat
.venv\Scripts\python.exe word_asr.py ^
    C:\Users\<PC_USER>\GrokBot-CallCapture\audio\call-2026-11-24-29-you.opus ^
    --start 2640 --duration 50 --out test-results\file_mode.json
```

Chunked mode, for a lag estimate on 1–2 second windows:

```bat
.venv\Scripts\python.exe word_asr.py INPUT.opus --start 2640 --duration 50 --chunk-seconds 2 --out test-results\chunk_mode.json
```

Each word in the JSON has `word`, `start`, `end`, and `probability`. Times
are seconds from the beginning of the decoded slice. Metrics include
real-time factor, process CPU percent, percent of all cores, and peak RAM.

`run_offline_test.py` picks a speech-rich 50-second window from a
**completed** recording (it refuses the live call stem), runs both modes,
and writes `test-results/summary.json`.

## Running alongside capture — risks

- The live capture process already has `base.en` loaded in its own venv.
  A second process loading the same model will add roughly the model's RAM
  (on the order of several hundred MB once CTranslate2 and ONNX runtime
  are in memory) and compete for the 4 CPU cores.
- Default `cpu_threads=2` and below-normal priority are there so capture
  and the live call keep the other two cores. If both run heavy work at
  once, word-ASR real-time factor will get worse, and capture
  transcription could slow.
- Do not start this against the live call recording, and do not start a
  live-mic loop from this folder while a call is being captured.
- Do not install into, upgrade, or restart the capture / IrisCall venv.


## Offline test results (2026-11-24, 11:55 PM to 11:58 PM MST)

Ran on the PC against a **completed** recording only:
`C:\Users\<PC_USER>\GrokBot-CallCapture\audio\call-2026-11-24-29-you.opus`,
a 50-second window starting 20 minutes in. The live call stem
(`call-2026-11-24-30`) was not used. The microphone was not opened. No
model was downloaded. Only JSON left the PC.

**File mode** (`word_timestamps=True` on the whole 50 s window):

- 113 words. Wall time 12.2 s. Real-time factor **0.243**.
- Peak RAM 166 MB. Process CPU 153% (about 38% of all 4 cores) with 2 threads.
- Timestamps were monotonic, with no overlaps and all words inside the window.
- Sentence-final pauses of 0.5 to 1.7 seconds lined up with the punctuation
  (after "package?", "item?", "built.").
- First 15 words (start–end, seconds):
  update 0.00–0.44, so 0.44–0.78, can 0.78–1.08, we 1.08–1.28,
  can 1.28–2.08, we 2.08–2.26, design 2.26–2.62, it 2.62–2.94,
  or 2.94–3.10, do 3.10–3.24, it 3.24–3.40, can 3.40–3.62,
  you 3.62–3.80, do 3.80–3.94, as 3.94–4.08.
- Known limitation: a few low-confidence words smear (one "concrete" was
  stretched over 3.5 s at probability 0.08; one "a" had zero duration).
  High-confidence words look tight.

**Chunked mode** (same window, 2.0 s chunks, no overlap):

- 25 chunks. Median wall **3.2 s** per chunk, mean 4.0 s, p95 9.8 s, max 11.2 s.
- Mean real-time factor 1.98. Peak RAM 164 MB.
- This does **not** reliably meet the 1–2 second lag target on this CPU.
  Short Whisper windows have a high per-call overhead. A streaming
  `sherpa-onnx` transducer is the follow-up if tighter lag is required.
  Batch/file mode is already well under real time, so alignment after a
  short buffer is fine tonight.

The compact report is `test-results/summary.json` (mirrored on the box).

## Approval and scope (voice call 8d6121ae, 11:44 PM MST, 2026-11-24)

Drayden approved installing a local recognizer with word-level timestamps
on his Windows PC. The live microphone was left off. Tests ran only on a
completed local recording; only text, timestamps, and metrics came back.
