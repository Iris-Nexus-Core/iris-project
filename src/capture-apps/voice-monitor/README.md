# Voice call monitor

## Purpose

This monitor watches Grok Bot's voice call capture from the outside, on this Linux box. It exists to catch calls that were heard live but never got a saved call file, like the call around 9 PM on October 23, 2026. It only reads. It never changes or deletes anything in the voice-calls folder or in Grok Bot's own data.

## What it watches

It checks two sources every 10 seconds.

1. Call files. Grok Bot's voice service writes one file per call to `/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls/call-<uuid>.json`, and only when the call ends. For each new file the monitor logs the file time, start time, end time, how the call ended, and the number of turns and nudges.
2. Live relays. While a call is live, each request relayed to the agent shows up within seconds in Grok Bot's local search index, `/home/box/agent-data/search-index.db`. Relays are stored there as user messages outside the main chat. The monitor opens this database read-only. It also sees the "The call ended" notice and the caller's last words that arrive when a call closes.

The search index does not record which call a relay came from. The monitor therefore logs live relays as "call-id-pending" and ties them to a call ID when a call file appears whose start and end times cover them (with one minute of slack). The MATCH line for that file says how many relays it accounts for and whether that differs from the nudge count in the file.

## What it flags

1. A FLAG line when relays or an end notice were seen, but no call file covering them appears within 10 minutes of the last activity. The line gives the first and last time we heard from that call.
2. A FLAG line when a call file has an ending other than `hung-up`, or has zero turns.
3. A FLAG line when a call file cannot be read.

If a flagged call's file shows up later, its MATCH line says the file arrived late.

## What it cannot see

It cannot see inside Grok Bot's voice service. It has no access to the audio, the speech recognition, the live turns, or the save step itself, so it cannot say why a save failed. It only sees what reaches the disk.

A call where nothing was relayed to the agent leaves no trace on disk until its file is written. If such a call is never saved, the monitor cannot detect it. The call around 9 PM on October 23 was like this: the search index has no relays and no end notice between 7:04 PM and 9:11 PM.

The search index also holds other messages sent to the agent outside the main chat. Most of them on this box are voice relays, but a message from another channel can be counted as a relay. This is one reason the relay count in a MATCH line can differ from the nudge count.

A long call with a quiet stretch of more than 10 minutes can be flagged before its file appears. The MATCH line clears this up when the file arrives.

## Files

All files live in `/workspace/voice-monitor/`.

1. `voice_monitor.py` is the monitor. It uses only the Python 3 standard library.
2. `monitor.log` is the event log. It has one line per event in the form `time MST | kind | call ID | details`. Each write is flushed and synced to disk. Lines from the first run that describe earlier calls today are marked `(backfill)`.
3. `state-A.json` and `state-B.json` hold the monitor's memory of what it has already seen. Each save goes to the older of the two files with a higher sequence number and a checksum. On start the monitor reads the newest valid one, so a crash during a save cannot corrupt its memory.
4. `monitor.pid` holds the process ID of the running monitor. `monitor.pid.lock` is a lock file that stops a second copy from running.
5. `daemon.out` collects anything the background process prints, such as errors.

## How to start, stop, and check it

Start it in the background. This is safe to run more than once, because it will not start a second copy.

    python3 /workspace/voice-monitor/voice_monitor.py start

Stop it.

    python3 /workspace/voice-monitor/voice_monitor.py stop

Check whether it is running.

    python3 /workspace/voice-monitor/voice_monitor.py status

Log a relay by hand, for example when the agent learns of a request that the monitor might not see.

    python3 /workspace/voice-monitor/voice_monitor.py note call-<uuid> "what was asked"

## Restarts

If the box restarts, the monitor stops and does not come back by itself. Run the start command again. It picks up from its saved state and does not repeat the backfill. Relays that arrived while it was down are still logged on the next start, because they are still in the search index.

## Crash Investigation Clues

Observation by Drayden, October 23, 2026: Grok Bot voice calls drop much less often when he stays steady in the Grok app, and much more often when he navigates around the phone, especially in the iCloud folder. Context switching on the phone may correlate with abnormal call terminations. This is an observation, not a confirmed cause. When a FLAG line appears, note whether he was switching apps at that time.

## Timestamp Precision (revision of October 23, 2026)

All times in `monitor.log` keep one-second granularity in the form `YYYY-MM-DD HH:MM:SS MST`, in Phoenix time. One-second granularity was the user's decision. It matches the existing log, keeps the log readable, and is enough to order events when reconstructing a crash.

When the monitor processes a new call file, it also writes a per-turn timeline to `/workspace/voice-monitor/timelines/<callId>.tsv` and adds one TIMELINE line to the log that gives the path. The file is tab-separated with a header row. Its columns are the absolute time in Phoenix time, the offset from the call's `startedAtMs` in whole seconds, the gap since the previous row in whole seconds, the speaker, the turn ID, and the first 80 characters of the text. Nudges that carry an `atMs` time are included as rows with the speaker `nudge`, and their request text fills the text column. The gap column counts the previous row of either kind. Rows are sorted by time. The file is saved atomically: it is written to a temporary file, synced, and then renamed into place.

All second values are truncated, not rounded. A turn at 21:33:25.9 is shown as 21:33:25, and an offset or gap of 1.9 seconds is shown as 1. Each offset and gap is truncated from the exact millisecond difference, so a gap can differ by one second from the difference between the two displayed clock times. A gap of 0 means the two events were less than one second apart.

A timeline can also be built on demand for any existing call file. This writes the TSV, adds a TIMELINE line to the log, and prints the gap described below. It does not change the monitor's state.

    python3 /workspace/voice-monitor/voice_monitor.py timeline call-<uuid>

When a call file is matched to live relays, the monitor also logs a RELAY-GAP line. It gives the time the last live relay for that call reached the search index, the call file's `endedAtMs`, and the gap between them in whole seconds.

Live relay times remain limited to the moment a relay reaches the search index. The voice service exposes per-turn times only in the call file, which it saves when the call ends, so turn-level times are available only after a call file exists. The monitor reads call files and never changes them, and it opens the search index read-only.

## Live Capture (October 26, 2026)

This is part 2 of Friday's design, the flush-and-buffer. It was built on October 26, 2026 at about 6:57 AM MST, after another call crashed that morning (call da132eec-a0cb-42b9-b0ef-a4eb0592eac9, around 6:50 AM MST) and left no call file. It runs inside the same monitor process and loop, not as a second daemon.

### What it does

Every 2.5 seconds the monitor reads the search index read-only and copies every new message that is outside the main chat to disk. Each one becomes one JSON line, and the file is synced to disk (fsync) after every line, before the next item is read. If the call crashes, everything that had reached this computer by then is already saved.

Lines go to `/workspace/voice-monitor/live-capture/day-<YYYY-MM-DD>.jsonl`, one file per Phoenix day. They are not split into per-call files, because nothing on the box knows a live call's ID. The code would write `call-<id>.jsonl` if an ID were ever available.

Each item line has these fields:

1. `time`: when the item reached the search index, in Phoenix time, as `YYYY-MM-DD HH:MM:SS MST`.
2. `captured_at`: when the monitor wrote it to disk.
3. `source`: `search-index.db messages (in_main_chat=0)`.
4. `speaker` and `role`: `user` is something the call sent to the agent. The kinds are `relay` (a request), `end` (the end-of-call notice), and `wrapup` (the caller's last words, relayed when a call ends normally). `assistant` with kind `reply` is a reply the agent sent back to the call.
5. `thread` and `entry_id`: for example `t801u` is a relay, and `t801s2321` and `t801s2322` are the replies to it.
6. `seq`, `call_id` (always empty while live), `call_id_status`, and `text`, which is the full text and is never shortened.

### What it captures and what it cannot

It captures four things. These are the requests relayed from the call to the agent, the agent's replies sent back to the voice channel, the end-of-call notice, and the caller's last words when a call ends normally. Agent replies are worth having even when a call file exists, because the call file's nudges record the request but leave `answer` empty.

It cannot capture the following.

1. Drayden's raw speech and the voice model's own spoken words. These stay inside Grok Bot's voice service and reach the disk only in the call file at call end. A crash loses them. The only exception is the "What the user said on the call" wrap-up, and it arrives only when a call ends normally.
2. The call ID and the channel name (`voice:call-<id>`). The search index has no column for either, and no other live file under `/home/box/agent-data` changes during a call. The only files that change are the search index and unrelated settings and lock files. Replies are tied to their request by thread ID instead.
3. Any message that never reaches the agent. A call with no relays leaves no capture.

As with the relay log, a message from a channel other than voice could also be captured, because the index does not record the channel.

### Matching to call files

When a call file appears, the monitor writes a `reconciled` line to the capture file. The line gives the call ID, the call file path, and the matched entry IDs. A CAPTURE-RECONCILED line goes to `monitor.log`. The capture is never deleted. Matching works as follows.

1. A relay matches a call when its text exactly equals one of the call file's nudge requests. If the text matches nothing, the relay matches a call only if it falls between that call's start and 5 seconds after its end. There is no slack before the start, so a relay from a call that crashed is not handed to the next call.
2. A reply follows its relay's thread, even when it arrives after the hang-up.
3. An end notice or wrap-up matches the call that ended closest to it, from 5 seconds before that call's end to 60 seconds after.

### When a call crashes

Anything that reached the index was already saved within about 2.5 seconds. If no call file covers those items within 10 minutes of the last activity, the monitor writes a `kept` line to the capture file and a CAPTURE-KEPT line to `monitor.log`. Both say that the capture is the surviving record. If the file arrives later anyway, its `reconciled` line lists those items under `previously_kept`.

If the monitor itself crashes, nothing that was already written is lost. When it restarts, it reads the entry IDs that are already in the capture files, so it never writes an item twice. A line cut off mid-write is left in place. The next write starts on a new line, and readers skip the broken one. The index keeps every message, so anything that arrived while the monitor was down is captured when it starts again.

### Files added

1. `live-capture/day-<date>.jsonl` holds the capture. New lines are only ever appended.
2. `live-capture/capture-state-A.json` and `capture-state-B.json` hold the capture's memory, which is which items have been matched or kept. They use the same two-file rotation with a sequence number and checksum as `state-A.json` and `state-B.json`.
3. `tests/test_live_capture.py` holds the tests, which use temporary copies only. Run them with `python3 -m unittest discover -s /workspace/voice-monitor/tests -v`.
4. `work-0655/` holds the staging copies used for this change.

To see a summary of the capture, run this command.

    python3 /workspace/voice-monitor/voice_monitor.py capture-status

The start, stop, and status commands have not changed. The monitor's start line in `monitor.log` now shows `capture=2.5s`, and a CAPTURE-START line follows it.

## Always-on (added 2026-11-08)
The box has no boot service manager (process 1 is tini), so nothing can start the monitor at boot. Two layers keep it up instead: (1) Iris runs the start command at the first relay of every voice call, which loses nothing because the start backfills from the search index; (2) ~/.bashrc starts it whenever an interactive terminal opens on the box. Drayden chose no time-based monitor check (2026-11-08). Cause of the Nov 6-8 outage: a box restart around 8:09 PM MST on Nov 6, with no auto-start and no alive check.
