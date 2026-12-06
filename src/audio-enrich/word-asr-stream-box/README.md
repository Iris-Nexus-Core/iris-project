# Box streaming word-level ASR (sherpa-onnx Nemotron)

Runs on Iris's computer, not on Drayden's PC. It reads the box receiver's
local PCM fan-out at **127.0.0.1:18795** and writes recognized words with
PC-capture-epoch timestamps to `/dev/shm/iris-audio/words.jsonl` (tmpfs,
last ~5 minutes). Raw audio from the live feed is never written to disk.

**Do not connect this to port 8790.** That port is box egress infrastructure.

## Model

NVIDIA Nemotron 3.5 ASR Streaming 0.6B INT8, 560 ms package
(`sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11`).
Official tarball SHA256
`c6bf5e0df765f9d5b43bc9e0536d4b4b3e7d40bdf5ecf13e45f134c51c05ae3a`.
Installed under `models/` (not dist/build/out/target/.cache).

## Live (already started 12:38 AM MST, 2026-11-25)

```bash
/workspace/iris/jobs/audio-enrich/word-asr-stream-box/.venv/bin/python -u \
  /workspace/iris/jobs/audio-enrich/word-asr-stream-box/stream_box.py \
  --live-pcm --fan-host 127.0.0.1 --fan-port 18795 --cpu-threads 2 \
  --words-jsonl /dev/shm/iris-audio/words.jsonl
```

Pid is in `live_pcm.pid`. The thinking box can read `words.jsonl`.

## Offline timing test

```bash
.venv/bin/python stream_box.py --audio test-audio/call-2026-11-24-29-you.opus \
  --start 1200 --duration 50 --out test-results/stream.json
```

The 50-second real-time test was interrupted at 12:37 AM MST before lag
numbers were written. Live lags on the call were then measured instead.
