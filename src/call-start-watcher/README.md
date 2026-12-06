# Call-start watcher


This is a long-running process on the box. It does **not** autostart on the PC or the phone. It is not wired into the live voice loop.

## What it does

It watches box-visible signals for a new voice call. When it sees one, it writes a pending-start-steps note so the parent, on first wake, knows what is already running and which previous-call snapshot to read. When it learns the 8-hex call id, it runs `start_buffer.sh <call8>` once (idempotent). When it sees the call end, it writes an end marker only. It does **not** seal, close out, or stop the close-out buffer.

## Detection source and latency

Investigated on the box against today's calls (2026-11-19).

| Signal | When it appears | Has the 8-hex id? |
|---|---|---|
| Audio-pipe session (`/workspace/audio-pipe/out/pc-YYYYMMDD-HHMMSS`, or a `start <sid>` line in `/workspace/audio-pipe/receiver/box_watcher.log`) | Mid-call | No |
| App voice-call JSON under `agent-data` / `sand-data` `voice-calls/` | At hangup only (birth ≈ endedAtMs) | Yes |
| `transcripts/relay/<id>.relay.txt` | At close-out, from that JSON | Yes |
| `search-index.db` live relays | At a request that wakes the parent | No |

**Chosen source:** audio-pipe, the earliest mid-call signal on the box. The PC starts the pipe about **6–10 seconds** after the app call starts (7 seconds on c79a4e76). The box then sees the session in **14–23 seconds** when the ntfy long-poll is healthy, or **53–91 seconds** when a 90-second subscription timeout is in progress (c79a4e76 was 90 seconds: start 7:11:08, box saw the session at 7:12:38). 10 of 12 of today's calls had a pipe session; two (`e72cd7eb`, `20c4ad4d`) did not.

The pipe session id is **not** the 8-hex call id. That id is not on the box mid-call. The voice-call JSON and the relay dump both appear only after hangup. A live relay in the search index also has no call id.

So the watcher records the pipe session immediately, and only runs `start_buffer.sh` once the id is known. The parent should notify it at first wake:

```bash
python3 /workspace/iris/jobs/call-start-watcher/call_start_watcher.py notify <call8>
```

or drop a file named `<call8>` in `/workspace/iris/jobs/call-start-watcher/drop/`.

A hangup JSON is used to bind the id and write the end marker. It does **not** start the buffer, because starting a watcher at hangup would race the close-out.

## Honest limits

- This watcher cannot put a snapshot into the voice side's head. Only a request that wakes the parent can do that. The pending note tells the parent which snapshot to read.
- Mid-call PC snapshots still need the parent (`ListMachines` + `archive_stage.py` + `CopyToBox`). The buffer can raise `pc_snapshot_due.json` once it is started, but the box cannot reach the PC on its own.
- If the audio-pipe is down and the parent is not woken, nothing on the box shows that a call is live until hangup, at which point this watcher will not start the buffer.
- Short pipe-only sessions with no notify and no call JSON (today there were four around 1:54–2:01 PM, likely tests) get a pending record and an end marker, and `start_buffer.sh` is not run.
- The previous 51-minute gap on c79a4e76 was "no start_buffer until first wake." After this build, the pending record starts at the pipe signal (~15–90 seconds). The buffer itself still starts at first wake, unless a later change makes the 8-hex id visible mid-call.

## Start, stop, status

```bash
/workspace/iris/jobs/call-start-watcher/start.sh
python3 /workspace/iris/jobs/call-start-watcher/call_start_watcher.py status
/workspace/iris/jobs/call-start-watcher/stop.sh
```

Stop also works by creating `/workspace/iris/jobs/call-start-watcher/STOP` (the process exits within about 2 seconds). The pid is in `/workspace/iris/jobs/call-start-watcher/run/watcher.pid`. If the box restarts, this process does not come back by itself; run `start.sh` again. It bootstraps existing pipe sessions and call files as historical so it will not replay them.

## Files

- Code and commands: `/workspace/iris/jobs/call-start-watcher/`
- Pending note (parent reads this on first wake): `/workspace/iris/ai-memory/closeout-buffer/_auto/pending_start_steps.txt`
- Live state: `/workspace/iris/ai-memory/closeout-buffer/_auto/current.json`
- Per-call, after the buffer starts: `/workspace/iris/ai-memory/closeout-buffer/<call8>/call_start_auto.json`
- End marker: `/workspace/iris/ai-memory/closeout-buffer/<call8>/call_end_auto.json` (or `_auto/sessions/<sid>.end.json` if the id was never known)
- Log: `/workspace/iris/jobs/call-start-watcher/logs/watcher.log`

## Tests

```bash
python3 /workspace/iris/jobs/call-start-watcher/tests/test_call_start_watcher.py
```

No pytest. The tests use a temp fixture (fake pipe out dir, fake voice-calls, stub `start_buffer` command). They do not touch live call buffers. An optional integration path that calls the real `start_buffer.sh` is in the same file and cleans up after itself.

## Hard limits observed

This job does not edit HOT_START, near_field_digest, the system prompt/profile, the live voice loop, IrisCall, the PC, call-start files, `epicenter.py`, `hot/epicenter.md`, the epicenter snapshot experiment folder, raw transcripts, or the standing close-out order. Existing closeout-buffer files were not edited. Nothing is backdated. No new packages were installed.


## Epicenter open at notify (2026-11-24, shipped OFF)

Toggle `epicenter_open_at_notify` in `config.json` is **false**. When it is later turned on, a successful `start_buffer.sh` on the notify path also runs `epicenter.py open --call <call8>` so the live buffer belongs to the new call, not a previous closed snapshot. A later notify for a buffer that is already running will still open the epicenter if that has not happened yet. Open is idempotent if the buffer is already live for that call. If `start_buffer.sh` fails, epicenter is not opened.

This is not in the spoken voice loop. Per-turn `epicenter.py turn` is still a separate, documented step and is not auto-wired here. How to enable: `/workspace/iris/reviews/midcall-helpers-2026-11-24/HOW_TO_ENABLE.md`.
