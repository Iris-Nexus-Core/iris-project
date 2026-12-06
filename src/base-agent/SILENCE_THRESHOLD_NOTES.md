# Silence threshold for buffered audio: build notes

**Prepared by:** Iris, at the direction of Drayden
**Date:** Monday, November 16, 2026. Approved 9:13 PM MST on voice call 26046414 ("we'll just wedge that into this current build we're doing"). Built 9:15 to 9:25 PM MST.
**Build sequence position:** after layered context and the self-healing log, immediately before the stall rule. Related item: "harden the pass condition", point 4 (long mutes are a separate case).
**Status:** Deployed to the PC capture folder at 9:21 PM MST as a file drop, while no capture was running. `watch_calls.py` starts a fresh `capture_call.py` for each call, so it takes effect on the next call. Nothing was restarted. It has not yet run on a real call.

## 1. What was found first (honest scope)

- In `capture_call.py` v3.1, the energy VAD (`TurnCollector`) already **does not buffer silence before a turn starts**. Audio is collected only from the first block over RMS 0.015, and a turn ends after about 0.69 s of silence. So, on the PC side, the speech model never received a long silent prefix. On call 2026-11-16-08 (234 turns), the longest caller turn was 13.2 s and there were no low-density turns.
- The long-silent-prefix cost Drayden described at 9:11 PM is most plausibly inside the Grok Bot app or voice service, which keeps the mic open during a hold. That path is not ours to change: Grok Bot and IrisCall are not modified.
- So what this build does on our side: (a) it makes the cap explicit and alignment-safe for every clip that reaches the model, and (b) it adds the missing piece, a clean, logged **hold event** that tells the caller's silence apart from a model-side stall.

## 2. What was built

| File (box: `/workspace/silence-threshold/`) | Role |
|---|---|
| `src/silence_gate.py` | New module: `SilenceConfig`, `trim_clip` with an alignment map, `map_to_source` / `map_to_trimmed`, `HoldTracker`, `HoldLog`, and the readers `read_holds`, `hold_intervals` and `classify_silence`. |
| `src/capture_call_v3_2.py` | `capture_call.py` v3.1 plus the gate wiring. Every gate call is inside try/except. If `silence_gate.py` is missing or fails, capture runs exactly as v3.1. |
| `src/silence_threshold.json` | Optional config. It is read once at the start of each call. Setting `"enabled": false` turns the gate off. |
| `tests/test_silence_gate.py`, `tests/test_run_smoke.py` | 21 tests (see section 5). |
| `test_results_2026-11-16.txt` | Saved output of the last test run. |

### 2a. Hold events: `logs\<stem>.holds.jsonl` (a new file per call)

- This is one JSON object per line, with `"schema": "silence_gate/1"` and an increasing `seq`.
- The `.txt` log and `.turns.jsonl` are not changed in format. Existing raw files are never touched.

Events:
- `gate_start`: includes the full config in force.
- `hold_start`, `hold_progress`, `hold_end`: per track (`You` or `Bot`).
  - The start is back-dated to where the silence began.
  - `flagged_at` and `flagged_after_s` say when the flag fired.
- `mutual_silence_start`, `mutual_silence_progress`, `mutual_silence_end`: both tracks silent. `awaiting` says who owes the next word:
  - `awaiting: "caller"`: the bot spoke last, so this is **the caller's silence** (hold, mute, or thinking), not a stall.
  - `awaiting: "bot"`: the caller spoke last, so the silence is on the model side. This is a **stall candidate**.
- Bot speech that ends within `echo_window_s` (1.0 s) of the caller's last speech still counts as the bot speaking last, because the Brio mic hears the bot too.
- `gate_stop`: per-track hold counts and totals. Any open hold is closed with `reason: "capture_stopped"`.

Only the mutual-silence events also go to `capture_status.log`, as a `HOLD …` line. Per-track events go to the sidecar only, so the status log stays quiet.

Silence is also measured on the wall clock (`tick()` every 0.2 s from the capture loop). The process loopback can deliver no packets at all while Grok Bot is quiet.

### 2b. Trim cap with alignment (per turn clip)

- Before a clip goes to faster-whisper, any silence longer than its cap is cut to a short pad:
  - leading silence: cut when over 0.5 s, keeping 0.25 s;
  - internal silence: cut when over 1.5 s, keeping 0.5 s (split around the gap);
  - trailing silence: cut when over 1.0 s, keeping 0.5 s.
- When anything is cut, the turn's `.turns.jsonl` record gets a `trim` object:
  - `source_s`, `kept_s`, `trimmed_s`;
  - `cuts: [[where, offset_s, duration_s], …]`;
  - `segments: [[src, dst, len], …]` in samples at 16 kHz.
- `duration_s` and `samples` stay the **source** values, so the start, duration and Opus slicing (turn_watcher, slice_turns) are unchanged.
- `silence_gate.map_to_source(segments, i)` takes a sample in the trimmed clip back to its exact source sample.
- With the current endpointing (0.69 s), the caps are not normally reached, so transcripts are unchanged at the defaults. The cap is a guarantee for any longer clip, for example if `SILENCE_SECONDS` is raised later or another consumer replays a hold.

Clock: every event time is wall-clock ISO-8601 with microseconds in America/Phoenix. That is the same clock as turns.jsonl `start` and the Opus sidecar `timeline_start`, so `sample = (t − timeline_start) × rate` on either track.

## 3. Defaults and why

| Setting | Default | Why |
|---|---|---|
| `vad_threshold` | 0.015 RMS | Same as the capture VAD, so "silence" means the same thing to the turn splitter and to the hold flag. |
| `hold_flag_s` | 10 s | Normal turn gaps and Iris's answer latency are a few seconds. 10 s is clearly a deliberate hold or mute, but still early enough for the stall rule to act well before this morning's 3.5-minute silence. |
| `hold_progress_every_s` | 30 s | A live reader can see a hold is still open without one line per block. |
| `echo_window_s` | 1.0 s | The mic picks up the bot's voice, so caller "speech" right after the bot finishes is usually echo. |
| `max_lead_silence_s` / `lead_pad_s` | 0.5 / 0.25 s | Whisper needs a little lead-in. Anything more is dead weight. |
| `max_internal_silence_s` / `internal_keep_s` | 1.5 / 0.5 s | Keeps natural mid-sentence pauses (prosody) and removes holds. |
| `max_trail_silence_s` / `trail_pad_s` | 1.0 / 0.5 s | Above the 0.69 s endpoint, so it never changes today's normal turns. |

## 4. How downstream code reads it (stall rule, pass condition point 4)

```python
import silence_gate as sg
ev = sg.read_holds(r"logs\call-2026-11-17-01.holds.jsonl")
sg.classify_silence(ev, some_datetime)   # "caller_hold" | "model_stall_candidate" | None
sg.hold_intervals(ev, mutual=True)       # [(start, end_or_None, start_record), ...]
sg.hold_intervals(ev, track="You")       # per-track caller holds (long mutes)
```

## 5. Tests (box, Python 3.13.5 and numpy 2.5.4, the same versions as the PC venv)

`python3 -m unittest discover -s tests -v`: **21 tests, all pass.** The tests cover:
- **Trim:** a 60 s silent prefix, a 20 s mid-turn hold, prefix plus hold plus trail together, short pauses left alone, an all-silent clip, and trim switched off. Every kept sample is checked to equal the source sample at the mapped index, and phrase onsets map back exactly.
- **Holds:**
  - caller hold after the bot spoke, with back-dating and a progress event;
  - stall candidate after the caller spoke;
  - mic echo of the bot;
  - a loopback that sends no packets;
  - normal back-and-forth that raises nothing;
  - holds still open at stop;
  - a configurable threshold;
  - the file reader and classifier.
- **Config:** a missing file, a valid file, an invalid file (rejected, so defaults are used), unreadable JSON, and the disabled switch.
- **Capture integration:**
  - A 90 s muted prefix is never buffered: the turn holds speech plus about 0.69 s, the onset time is correct, and holds of 90 s and about 20 s are logged.
  - With a longer endpoint, trim fires: the model gets the shorter clip, and the turns.jsonl `duration_s` stays the source duration, with the trim map.
  - Gate exceptions never stop capture.
  - Without `silence_gate.py`, capture behaves as v3.1.
  - The built-in `--selftest` still passes.
- **run() smoke test:** a full `capture_call.run()` with mocked devices and model. The config is read, the header line is added, the holds sidecar is written, and capture stops cleanly.

Not tested: real Windows devices, and a real call. The first real check will be the next call.

## 6. PC state (machine <PC_HOSTNAME>)

Live in `C:\Users\<PC_USER>\GrokBot-CallCapture`:
- `capture_call.py` is now v3.2 (SHA-256 B5DE8372…53C4).
- `capture_call_v3_2.py` is the same file.
- `silence_gate.py` (15F9E15D…6AB6A53) is new.
- `silence_threshold.json` (9AD234BA…8270062) is new.

Backup: `capture_call.py.backup-2026-11-16-2122`, which is v3.1 (F4B0A3CE…088C0B), hash-verified.

Staging copy: `staged-silence-threshold-2026-11-16\`.

Not changed: watch_calls.py, audio_writer, turn_watcher, IrisCall, Grok Bot, and all logs and audio. No process was started, stopped or restarted.

**Rollback** (only between calls, with no capture running): copy `capture_call.py.backup-2026-11-16-2122` over `capture_call.py`. Alternatively, set `"enabled": false` in `silence_threshold.json`, which needs no code change.

**First-call check:**
- the log header has a `# Hold events …` line;
- capture_status.log has `Silence gate on (…silence_threshold.json)`;
- `logs\<stem>.holds.jsonl` exists and starts with `gate_start`.

## 7. Open choices for Drayden

1. **The 10 s hold flag.** Shorter (5 to 6 s) catches stalls sooner, but it flags more ordinary thinking pauses.
2. **Noise is not silence.** Background audio over 0.015 RMS (for example YouTube playing) still counts as speech. It cannot raise a hold, and it can reach whisper as hallucinated text ("ugh… ugh…" at 9:08 PM). A noise-floor or speech-likeness check would be a separate item.
3. **The cost inside Grok Bot itself.** Silence buffered inside the Grok Bot app or voice service during a mute cannot be trimmed from the capture side. The hold events make it measurable: the time from `mutual_silence_end` to the next bot reply after a long hold can be compared against short holds.
4. **Wiring the stall rule.** The stall rule (next in the sequence) would read `mutual_silence_start` events with `awaiting: "bot"`.
