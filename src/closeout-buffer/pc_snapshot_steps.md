# Mid-call PC snapshot steps (parent/agent)

Config flag `mid_call_pc_snapshots` is ON. Interval: 180 seconds. The box watcher only writes `pc_snapshot_due.json`. It never runs these steps itself.

Use only when a watcher is running for an *open* call, and never while a separate close-out is already securing the official log.

1. ListMachines; choose <PC_HOSTNAME> (do not pick any other machine).
2. Shell, on that machine only: run the existing `archive_stage.py` (safe mid-call, read-only on `logs\`, temp-then-replace `outbox\stage.zip`). Do not restart capture. Do not touch IrisCall. Install nothing. Do not add autostart.
3. CopyToBox the resulting `stage.zip` onto the box.
4. Ingest, box-side only:

```bash
python3 /workspace/opentrain/jobs/closeout-buffer/ingest_pc_partial.py <call8> <path-to-zip-on-the-box>
```

Or copy the zip into `/workspace/opentrain/jobs/closeout-buffer/pc-drop/<call8>/` and let the watcher ingest it on the next tick.

The ingest stores a copy under `ai-memory/closeout-buffer/<call8>/pc-snapshots/` and writes a `pc_partial_ref` chunk. It does not write `transcripts/raw/`. Official `archive_call.py sync` of a partial remains a parent/close-out step.


---

## Snapshot due helper (built 2026-11-24, shipped OFF)

A box-side helper, `snapshot_due_helper.py`, can check the due flag and ingest a zip already on the box. It never talks to the PC. The live toggle `snapshot_due_helper_enabled` is **false**. Until it is turned on (see `/workspace/iris/reviews/midcall-helpers-2026-11-24/HOW_TO_ENABLE.md`), keep using the steps above, and do not treat `snapshot_due_helper.py check` exit 0 as an instruction to run the PC steps.

When the toggle is on, the parent command is:

```bash
python3 /workspace/iris/jobs/closeout-buffer/snapshot_due_helper.py check --call <call8>
```

Exit 2 means a snapshot is due. After ListMachines + `archive_stage.py` + CopyToBox (same rules as above, off the spoken turn path):

```bash
python3 /workspace/iris/jobs/closeout-buffer/snapshot_due_helper.py ingest <call8> <path-to-zip-on-the-box>
```

Ingest through the helper acknowledges the due flag only after a successful ingest. The low-level `ingest_pc_partial.py` command is unchanged and does not acknowledge the flag.
