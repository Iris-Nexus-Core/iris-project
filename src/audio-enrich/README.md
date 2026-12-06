# Audio input enrichment for the thinking box (jobs/audio-enrich)

Built 2026-11-24, about 11:20 PM to 11:45 PM MST, at Drayden's direction on voice call 8d6121ae.
speech-to-text, and keeps no voiceprints or speaker identity. **Raw audio never leaves the PC.**

**Status at 11:36 PM MST: built and tested on the box, everything OFF. Superseded by the 11:41 PM update at the end of this file:** box toggles ON (audio_enrich_enabled, speech_enabled; sync and the audio stream still off), PC files copied, live capture not started.
- `audio_enrich_enabled` is false. It gates the box side: the ingest and the thinking-box hook.
- `speech_enabled` is false. It gates the prosody layer. The PC script also has its own `--speech` flag, which is off by default.
- The PC script is **staged here only**. It has not been copied to, installed on or run on the PC. That waits for Drayden's approval.
- The running thinking box was not restarted, so it does not have the hook loaded yet.
- Model calls stay OFF (`model_enabled` false). The hook never feeds the THOUGHT path.

## The two layers, plainly
1. **Ambient sketch ("weather").** Once a second, the PC sends about 400 bytes of numbers describing the room. These are 8 log-spaced band levels from 60 Hz to 8 kHz, the overall level in dBFS, the spectral centroid, flatness, 85% rolloff, flux (onsets), zero-crossing rate and the noise floor per band. There are no words and no audio.
   On the box, `weather.py` keeps a slow moving average and a variance for each value. Steady conditions stay quiet background.
   A **notice** fires only when the room leaves its baseline: the departure score must reach `z_threshold` (3) and some value must move by at least `min_delta_db` (6 dB), for `notice_seconds` (3 s).
   - A notice ends after `end_hold_seconds` (5 s) back inside the baseline.
   - During a notice the baseline keeps learning at a tenth of the normal speed. A change that stays is therefore marked **absorbed**, meaning it has become the new normal. A 12 dB step was absorbed after about 4.5 minutes in the tests.
   - A one-second spike in flux together with a jump of 10 dB or more over the previous second is a **transient** notice, such as a door or a clatter. This works even during another notice.
2. **Separation of speech from ambient.** Every 16 ms frame gets a voice-activity decision based on these tests:
   - energy at least 6 dB over the adaptive noise floor
   - at least 25% of the energy in 300 to 3400 Hz
   - low spectral flatness (voices are peaky, fans are flat)
   - a zero-crossing-rate cap
   - a voicing check: YIN periodicity, with pitch between 70 and 400 Hz
   - a steadiness veto: a spectrum that stays the same for half a second is a hum or beep, not a voice
   
   Raw hits are smoothed: 2 of 3 frames switch speech on, and a 190 ms hangover keeps it on.
   - **The noise floor learns only from non-speech frames,** using minimum statistics. There is a 5 s escape so that a room that got louder is still learned.
   - **Non-speech frames go to the ambient sketch. Speech frames never do.** A 128 ms pre-roll guard also keeps out the soft start of a word that comes just before the detector switches on. A second that is mostly speech sends `ambient: null`, and the box baseline holds rather than guess.
   - **Speech frames** are cleaned with a Wiener-style mask (decision-directed, gain floor 0.1) against that noise floor. Prosody is measured on the cleaned stream: pitch median, spread and range in semitones, pitch slope, energy contour, a speaking-rate proxy (syllable-like energy peaks per second) and pauses.
   - Speech goes out as one `speech_segment` line per utterance, **only when the speech layer is ON**.

## Files
- `pc/iris_audio_dsp.py`: all the signal processing, in numpy only. The PC uses it, and the box tests import the same file.
- `pc/audio_features_pc.py`: the PC capture script. It opens the mic in WASAPI shared mode, as `capture_call.py` does, and resamples to 16 kHz in memory. It writes feature JSON lines to `outbox\features-YYYYMMDD-HHMMSS.jsonl`, with a new file every 5 minutes, and stops when a file named `STOP` appears.
  - `--probe` lists the input devices and opens nothing.
  - `--selftest` runs on synthetic signals only, with no mic.
  - `--speech` adds prosody.
- `pc/requirements.txt`: numpy and sounddevice. Both are already in the call-capture environment, according to `capture_call.py`.
- `weather.py`: the box-side baseline, notices, a plain-text weather summary and the triage items.
- `ingest.py`: reads the `*.jsonl` files in `incoming/`. It keeps a byte offset per file, so growing or re-copied files and partial lines are safe, checks every line, and writes `state/ambient_state.json`.
  - `once` and `run` refuse to work while `audio_enrich_enabled` is false, unless given `--force`.
  - `status` shows the current state.
  - `simulate` runs an end-to-end synthetic room.
- `tb_hook.py`: `merge(triage_result, cfg_path, top_n)` is called from `Box.write_snapshot()`.
  - When disabled, it returns the same object untouched.
  - When enabled, it returns a copy with `ambient` (summary and notices), and the ambient items are merged into `relevant` by score. The weather item scores 0.05. A notice scores 0.65, and its score decays with a 90 s half-life after it ends. It never mutates `triage.result`, so the model path never sees ambient items.
- `synth.py`: synthetic test signals: pink noise, hum, tones, and a speech-like voiced AM/FM signal with formants and fricatives.
- `tests/test_audio_enrich.py`: 24 tests. The numbers from the last run are in `tests/last_results.json`.

## Thinking-box wiring (minimal, backed up)
- `jobs/thinking-box/thinking_box.py`: about 20 lines were added. `_load_audio_hook()` loads `tb_hook.py` by file path, with no sys.path change. If it is missing or broken, the result is None. `write_snapshot()` makes one call to `_audio_hook.merge(...)`.
  - Backup: `thinking_box.py.backup-2026-11-24-2332-pre-audio`.
- `config/thinking_box.json`: a new top-level `audio_enrich` block, with both toggles false. The `thinking_box` block itself was not changed.
  - Backup: `thinking_box.json.backup-2026-11-24-2332-pre-audio`.
- `triage.py` was not touched.
- The running box (pid 1735184) was not restarted. It reloaded the config at 11:32:50 PM MST without error and keeps running as before.
- **Rollback:** restore the two backups, or leave the toggles false. Both are no-ops.

## Data path (when approved)
1. On the PC, run `audio_features_pc.py` from its own folder, for example `C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\`. It does not touch call capture.
2. The `.jsonl` files arrive in `outbox\`.
3. The box copies them into `jobs/audio-enrich/incoming/` the same way it copies `stage.zip` today, with CopyToBox.
4. Run `python3 ingest.py run`. It is a separate process and never runs inside the thinking box.
5. The snapshot hook picks up `state/ambient_state.json`. Anything older than 120 s is treated as stale and adds nothing.

There is no continuous push from the PC to the box today, so the weather is only as live as the copy schedule.

## Privacy
- The speech stream covers anyone in the room, including Guest. **Her voice needs her own consent.** That is why the speech layer has a separate toggle on both the PC and the box, and it ships off.
- With the speech layer off, the PC emits no prosody, and the box drops any `speech_segment` line it receives.
- Each ambient line still includes `speech_frac`, which is the fraction of each second judged to be voice. That is one number per second.
- There are no voiceprints, no speaker identification and no speech-to-text.
- No audio is written anywhere. Audio is held in memory for about 50 ms per frame.

## Tests
`cd jobs/audio-enrich && python3 -m unittest discover -s tests -t .`

---
## Update 2026-11-24, 11:41 PM to 11:58 PM MST (call 8d6121ae, approved by Drayden at 11:40, 11:42 and 11:46 PM)

### "Guest's here" switch (a plain flag, with no voiceprint and no speaker identification)
- **On the box:** `python3 ingest.py guest on|off|status` writes `audio_enrich.guest_here`.
  - A running ingest applies it within about a second. While it's on, the box drops `speech_segment` lines and empties the speech data it holds; ambient keeps running.
  - The poller drops speech lines too.
  - The audio receiver empties its in-memory ring and beats and holds nothing.
  - The snapshot hook shows `guest_here` and carries no speech or audio data.
- **On the PC:** a `GUEST_HERE` file in the audio-features folder. `guest_on.bat` creates it and `guest_off.bat` removes it, and the script checks it about once a second.
  - While it's there, no prosody is computed, no `speech_segment` lines are written, and **no audio packets are sent**: the stream sends one "paused" control message and then nothing.
  - Ambient measurements continue. Each change is logged as a `mode` line.

### Measurement door, synced every 30 s
- `pc/doors.py` is the PC server. It uses one port (8768, bound to 127.0.0.1), its own cloudflared quick tunnel (a second cloudflared process using `..\audio-pipe\cloudflared.exe`; the running pipe is untouched) and its own token, `features_token.txt`. That token is not the audio pipe's.
  - **Read-only HTTP:** `GET /files` and `GET /file/<features-YYYYMMDD-HHMMSS.jsonl>?offset=N`, returning at most 1 MiB, cut at a newline. Anything else gets a 404, and any request without the token gets a 401.
  - `pc/features_server.py` is a measurement-only stdlib fallback.
- **The tunnel address** is handed over the same way the Nov 18 audio pipe did it: encrypted and signed, on ntfy.sh, under a topic derived from the token (`pc/af_common.py`). It is re-posted every 4 minutes, and `--no-ntfy` turns that off.
- **Freshness:** the PC flushes every line and the box reads each file from where it left off, so files don't need shorter rotation. A line written on the PC reaches the box within one poll interval.
- **`features_poller.py`** (box) fetches new lines every `poll_seconds` (30, clamped to 5 to 600), checks each one with `ingest.validate`, and appends to `incoming/`, where `ingest.py run` picks them up. It keeps per-file offsets in `state/poller_state.json`. The box token is at `secrets/features_token.txt` (0600, never printed).

### Compressed-audio door (rule change at 11:46 PM MST: Opus may cross the wire, raw audio never does)
- **PC side** (`audio_features_pc.py --serve --stream`): the same capture callback, using 20 ms mic blocks when streaming, feeds both the measurements and `audio_stream.OpusEncoder` (PyAV libopus: 16 kbps VBR, voip mode, mono 16 kHz, 20 ms frames).
  - Each packet goes out as one WebSocket binary message on `/audio`: an 8-byte header (sequence number plus capture time in ms from t0) and the Opus payload. t0 is sent once in a JSON hello.
  - A slow client loses its oldest packets (3 s queue) rather than blocking capture.
- **Box side** (`audio_receiver.py`, which needs `jobs/audio-enrich/.venv` with websockets and the system PyAV): decodes each packet. **My choice for storage:**
  - The decoded PCM is held only in this process's memory: a 30 s ring (about 1.9 MB) indexed by PC capture time, with silence padded across gaps so time stays aligned.
  - **Nothing audio is written to disk.**
  - At 30 Hz it publishes beat records `[t_capture, level_dbfs, speech, f0_hz]` to `/dev/shm/iris-audio/beats.json`. That is RAM-backed, holds the last 3 s (90 beats) with no samples, and is replaced atomically. Status goes to `status.json`.
  - The thinking-box hook adds them to the snapshot as `audio` when they are less than 2 s old.
  - Beats use the PC's epoch capture time, the same clock as the turns' `t`. Clock offset is reported, not corrected (latency includes it).
- **Not done:** reading the beats on every heartbeat inside the box. That would need a second small edit to `thinking_box.py` and a restart. Today the hook adds them whenever the box writes a snapshot.

### Measured: localhost only, synthetic speech, no mic, no tunnel
- On the box (`tests/last_stream_results.json`):
  - latency from the end of a packet's audio to decoded on the box: 1.7 ms median, 2.0 ms 95th percentile
  - 69 bytes per 30 Hz beat including the header; the Opus payload alone is 56 bytes per beat, about 16.6 kbps
  - encode 21 ms of CPU per second of audio; decode plus DSP 31 ms per second
  - zero packets during the "Guest's here" pause, and the ring and beats were emptied
  - speech-detection accuracy on the decoded Opus audio was 0.852, against 0.860 on the original
- On the PC, with its own .venv and loopback, in the selftest: 65 bytes per beat, latency 2.7 ms median and 4.0 ms 95th percentile, encode 42 to 47 ms of CPU per second (about 4 to 5% of one core), zero packets while paused.
- **Over the real tunnel**, expect the cloudflared and internet round trip on top of this (roughly 50 to 150 ms; my estimate, not measured). Each 20 ms packet also gets WebSocket and TLS framing, about 30 bytes per message, so on the wire it is closer to about 110 bytes per beat. Sending 2 packets per message would roughly halve that overhead at a cost of 20 ms more delay; that choice is open.

### The Nov 18 audio pipe
- Its box side (`/workspace/audio-pipe`, `box_watcher.py`, the receiver) is **archived and not running**: `/workspace/iris/backups/audio-pipeline-leftovers-archive-2026-11-24.tar.gz`. I did not restore or restart it.
- On the PC, the sender (pid 13300, `--mode serve --tunnel`), the launcher (14232) and their cloudflared (12040, port 8778) are still running from the 9:35 PM call start, and nothing on the box connects to them.
- This build does not depend on the old box side. It reuses only `cloudflared.exe` (read-only) and copies the ntfy hand-off scheme, with its own token and labels.

### PC folder: C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features
- **Files:** `audio_features_pc.py`, `iris_audio_dsp.py`, `audio_stream.py`, `doors.py`, `af_common.py`, `features_server.py`, `guest_on.bat`, `guest_off.bat`, `start_features.bat`, `stop_features.bat`, `requirements.txt`, `features_token.txt`, and `.venv`.
- **`.venv`** was created with Python 3.13 and holds numpy 2.5.5, sounddevice 0.5.6, av 19.0.2 and websockets 17.4. The call-capture venv (`C:\Users\<PC_USER>\IrisCall-Windows\.venv`) was only used read-only for the import check and `--probe`/`--selftest`; it has numpy 2.5.4 and sounddevice 0.5.6.
- **Not started:** no live mic capture, and no server or tunnel has been started.

---
## Update 2026-11-27, about 4:52–5:00 PM MST (call 7af6abd8): red-flag watchdog and auto-recovery

A drop during a live voice call is a red-flag failure, not a quiet log line. A drop with no active call (typical hangup; Drayden often shuts the PC then) is an expected disconnect.

- Watchdog: `pipe_watchdog.py` (box). Config toggle: `/workspace/iris/config/audio_pipe_alert.json` (`enabled`).
- Recovery while a call is live: the receiver reconnects on its own (2 s reset after a session that had packets, from the 4:54 PM receiver fix). If there is still no audio at about 30 s, the box sends a sealed `start` to a PC helper (`pc/pipe_helper.py`, staged, not installed — the PC was offline). If there is still no audio at about 60 s, it raises RED.
- Alerts: `/workspace/iris/alerts/status.json` (`active_red == true` is the chat-routine condition), `/workspace/iris/alerts/active/audio_pipe_<timestamp>.json`, `alerts/alerts.log`, `alerts/call_open.txt`.
- A powered-off PC cannot be started remotely. PC install steps: `pc/INSTALL_PIPE_HELPER.md`.
- This update does not change `audio_receiver.py` or `stream_box.py` behavior. The 4:54 PM receiver keepalive/backoff fix is separate (backups in `backups/*-1654-pre-keepalive-fix`).
- Reference note: `ai-memory/topics/Audio_Input_Pipeline.md`.


---
## Update 2026-11-27, about 5:20 PM MST (call 7af6abd8): unified maintenance system

The watchdog, auto-recovery, reconnect reset, keepalive tuning and the diagnostic taps are now one maintenance system. Single config: `/workspace/iris/config/audio_pipe_maintenance.json` (components, one owner per recovery action, timing values, TEMPORARY diagnostics). The watchdog reads PC start (30 s), RED (60 s) and the resend gap from it. New: `pipe_maintenance.py` (`audit`, `status`), `pipe_watchdog.py maint`, `tests/test_pipe_maintenance.py`. Doc: `ai-memory/topics/Audio_Pipe_Maintenance_System.md`. The receiver, recognizer and PC files were not changed.

## 2026-11-27 8:45 PM MST cleanup (call e478032b, Drayden)

- **Beats are live again, derived on the box.** `beats_from_fan.py` (start: `start_beats_from_fan.sh`; stop: touch `state/BEATS_STOP`) is one more localhost client of the pc_hosted_pull fan-out (127.0.0.1:18800). It runs the same DSP and writes `/dev/shm/iris-audio/beats.json` (30 Hz, last 3 s: t, level dBFS, speech, f0 Hz). No raw audio to disk; pauses and clears when `audio_enrich.guest_here` is true. Log: `logs/beats_from_fan.log`.
- **The ambient "weather" feed is RETIRED.** It came from `features-box-*.jsonl` written by the retired `audio_receiver.py`. Nothing writes `incoming/` any more, so `ingest.py run` (pid 1750043) was stopped. `state/ambient_state.json` (last written 7:03 PM MST), `state/status.json` and `incoming/` are FROZEN HISTORY, not live. `tb_hook.py` already reports ambient as stale after `stale_seconds`. Do not read those files as current. Bringing weather back would need the baseline logic in `weather.py` fed from the fan; not built.
- `audio_receiver.py`, `features_poller.py` stay as rollback code only.
