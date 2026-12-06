# Incremental close-out buffer



## Purpose

Move mechanical close-out work into self-contained, sequenced chunks during a call, off the voice turn path, so hangup can shrink to closing flags, a completeness check, and pointer finalization. Official writes (SUMMARIES, Wins, hot files, HOT_START, journal, `epicenter.py close`, canonical digest, digest-check, OneDrive, core_gate) still stay in the existing close-out pass until Drayden approves swapping those steps.

## Defaults (config flags)

File: `config.json`

| Flag | Value | Meaning |
|---|---|---|
| `drafts_writer` | `mechanical_watcher` | Indexes and pointers only. No prose drafts, no extra work on voice turns. `epicenter.py` is unchanged. |
| `mid_call_pc_snapshots` | `true` (ON) | A due flag is written every 180 seconds. The watcher never touches the PC. |
| `working_digest_in_buffer` | `true` | A working digest is stored as `digest_work` chunks only. |
| `canonical_digest_at_close_only` | `true` | Canonical `hot/near_field_digest.txt` is still built at close and must pass digest-check. |

## Per-call commands (next call, and each call after)

Start at the beginning of a new call, after you have the 8-hex id. Do **not** start this for a call whose close-out is already in progress.

```bash
/workspace/iris/jobs/closeout-buffer/start_buffer.sh <call8>
```

Example: `.../start_buffer.sh a1b2c3d4` (a full uuid is also accepted; the first 8 hex characters are used).

This starts a detached watcher, writes `run/<call8>.pid` and `run/current_call`, and logs to `logs/watcher-<call8>.log`. It will not start if another watcher is still running, or if that call is already sealed or listed in `last_call_closed.json`.

When the call ends, **before** (or at the start of) close-out:

```bash
/workspace/iris/jobs/closeout-buffer/stop_buffer.sh <call8>
```

This stops the process, removes the pid file and `current_call` if it matches, and leaves the buffer directory in place. It does not seal and does not delete chunks.

Then verify and seal the buffer (still does **not** run official close-out writes):

```bash
/workspace/iris/jobs/closeout-buffer/seal_buffer.sh <call8>
```

Same thing as `python3 /workspace/iris/jobs/closeout-buffer/seal_buffer.py <call8>`. The report is printed as JSON and written to `verify_report.json`. On success, `state` becomes `sealed` and a copy is placed at `ai-memory/closeout-buffer/sealed/<call8>/`. The working copy is kept as an audit trail, not reused.

Verify only, without sealing:

```bash
python3 /workspace/iris/jobs/closeout-buffer/seal_buffer.py <call8> --verify-only
```

Each new call gets its own directory. A sealed call cannot be reopened. Stop and seal one call before starting the next watcher. Dead pid files are cleaned on the next start. That is the repeated close/reopen cycle, with no leftover process state.

## Mid-call PC snapshots (flag ON; parent/agent runs the PC step)

The watcher does **not** run `archive_stage.py`, does not use ListMachines, and does not touch IrisCall or capture. When a snapshot is due it writes:

`/workspace/iris/ai-memory/closeout-buffer/<call8>/pc_snapshot_due.json`

Then the parent or agent, at a modest interval (180 seconds in config), should:

1. `ListMachines` and choose **<PC_HOSTNAME>**.
2. Run **only** `archive_stage.py` on that machine (already documented safe mid-call; read-only on logs; temp-then-replace `stage.zip`). Do not restart capture. Do not touch IrisCall. Install nothing. No autostart.
3. `CopyToBox` the `stage.zip`.
4. Ingest it into the buffer (box-local copy only; does not write `transcripts/raw`):

```bash
python3 /workspace/iris/jobs/closeout-buffer/ingest_pc_partial.py <call8> <path-to-zip>
```

If a zip is dropped in `/workspace/iris/jobs/closeout-buffer/pc-drop/<call8>/`, the watcher will ingest it on the next tick. Official `archive_call.py sync` of a partial remains a close-out / parent step, as today.

Do not run the PC snapshot steps while another close-out is already securing the official log.

## What remains to activate (not done in this build)

1. At the **next** call start, run `start_buffer.sh <call8>`.
2. During that call, honor `pc_snapshot_due.json` with the ListMachines + `archive_stage.py` + CopyToBox + ingest steps above. Never from the turn path.
3. At hangup: `stop_buffer.sh <call8>`, then `seal_buffer.sh <call8>`.
4. Keep the standing close-out order as it is, for now. Official log first, then SUMMARIES / Wins / hot files / HOT_START / journal / `epicenter.py close` / canonical digest / digest-check / unclosed-calls / OneDrive / core_gate. The sealed buffer is an input and a safety net, not a replacement.
5. After several call cycles, decide whether to swap official drafts in from the buffer. That is a separate approval. Prose drafts (`summary_draft`, etc.) are supported in the format but are not written by the mechanical watcher.

## Snapshot due helper (2026-11-24, shipped OFF)

`snapshot_due_helper.py` checks `pc_snapshot_due.json` and, when enabled, ingests a zip already on the box and acknowledges the flag only after success. It never talks to the PC, never touches IrisCall, and is not on the spoken turn path. Live config: `snapshot_due_helper_enabled` is false. Parent steps and how to turn it on: `/workspace/iris/reviews/midcall-helpers-2026-11-24/HOW_TO_ENABLE.md`. Toggle analysis: `/workspace/iris/reviews/midcall-helpers-2026-11-24/TOGGLE_ANALYSIS.md`. Tests: `tests/test_snapshot_due_helper.py`.

## Tests

```bash
python3 /workspace/iris/jobs/closeout-buffer/tests/test_icb.py
```

No pytest. Coverage: mid-chunk drop (partial tmp write), gaps, duplicates, out-of-order arrival, stale chunks (wrong id / sealed / last_call_closed), seal success and failure, box-restart recovery of `head.json` from the manifest, turn-path independence, repeated start/stop/seal with no leftover pid state, and a read-only replay of call 20c4ad4d's app/relay/epicenter data (archives are hashed before and after; the live buffer root is not used).

## Layout

- Code and commands: `/workspace/iris/jobs/closeout-buffer/`
- Runtime buffers (not a call-start file): `/workspace/iris/ai-memory/closeout-buffer/<call8>/` and `sealed/<call8>/`

## Hard limits observed

This job does not edit HOT_START, near_field_digest, the system prompt/profile, the live voice loop, IrisCall, the PC, call-start files, `epicenter.py`, `hot/epicenter.md`, the epicenter snapshot experiment folder, raw transcripts, or the standing close-out order docs. SUMMARIES is not touched (append-only remains a close-out rule). Nothing is backdated. No core file is changed, so `core_gate.py` was not required for this build.
