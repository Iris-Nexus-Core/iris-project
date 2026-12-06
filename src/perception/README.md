# Perception store (separate channel)

Requested by Drayden on voice call 2de6b802, 2026-11-18, 9:30 AM MST. Built the same morning. This was an architectural choice to keep the group-presence window robust. It was not done for performance.

## What it is

Perception is everything that comes from the two-way audio capture rather than from what was said. It covers:
- turn-timing and hold sidecars
- raw-audio pointers (the Opus files stay on the PC; only their paths are indexed, never copied)
- the capture's source labels (which mic, which app the bot side came from)
- echo flags (mic lines that are Iris's own voice heard back)
- the mm-artifact log, the stall and interruption ledgers, the observable-layer records, and the written voice-profile description

No voiceprints exist here or are stored. Audio may leave the PC when needed for processing (for example, cloud speech-to-text), with Drayden's explicit approval given on voice call c772f89e, November 18, 2026. Where another person's audio is involved, their consent is still required.

The capture itself is unchanged and keeps recording both sides. Only the routing changed: perception arrives here, on its own channel, and the context path does not read it.

## Switch

`perception_split.enabled` in `/workspace/iris/config/perception_split.json`:
- `true` is the default and means the split is on.
- `false` brings back the old path. The code for both paths is kept.
- Env override: `PERCEPTION_SPLIT_ENABLED=1|0`.

## How Iris uses it

    python3 /workspace/iris/perception/perception.py status          # flag, index, prefs, last pull, due?
    python3 /workspace/iris/perception/perception.py index           # refresh after archive_call.py sync (read-only on sources)
    python3 /workspace/iris/perception/perception.py pull            # uses prefs (default: low quality, 4,000 B cap)
    python3 /workspace/iris/perception/perception.py pull --call 2026-11-17-08 --quality standard
    python3 /workspace/iris/perception/perception.py pull --since last --quality full --max-bytes 8000
    python3 /workspace/iris/perception/perception.py prefs set default_quality=standard pull_mode=every_n_calls every_n_calls=3
    python3 /workspace/iris/perception/perception.py due             # advisory only; skipping is fine
    python3 /workspace/iris/perception/perception.py audit-context   # checks the context-path files for perception leaks

Quality levels:
- `low` gives one line per call: mic and agent line counts, echo count and share, holds and the longest mutual silence, the number of audio files on the PC, and a flag when the agent side is thin.
- `standard` adds the mic and agent source labels and the first 5 echo lines.
- `full` adds every echo line, the audio paths and the sidecar paths.

Each pull is bounded by `max_bytes` and logged in `pulls.jsonl`.

## Preferences (`prefs.json`)

Iris sets these values; nothing reads them to push anything into context:
- `pull_mode` is one of `on_demand`, `at_close_out` or `every_n_calls`.
- `every_n_calls`
- `default_quality`
- `max_bytes`
- `kinds`
- `gaps_ok`

`auto_inject` is locked to false.

## Files

| Path | What |
|---|---|
| index.jsonl | one row per artifact: kind, call, path, location (box or pc), bytes, sha256 (previous build kept as .prev) |
| MANIFEST.json | counts per kind, newest call, flag state, rules |
| derived/echo/<call>.echo.jsonl | echo-suspect mic lines per call (derived; raw transcripts are never edited) |
| prefs.json | Iris's pull preferences |
| pulls.jsonl | append-only log of pulls |
| perception_flag.py | the switch and the echo measure (shared by post_interaction_capture.py and the staged PC digest) |

Echo measure: a mic line of 3 or more words counts as an echo when at least 80% of its words occur in the agent's speech within 40 seconds. The agent's speech is taken from the log's Bot or Them lines and, on the box, from the app's call records. This is the measure used in the 2026-11-18 context-regression rerun.
