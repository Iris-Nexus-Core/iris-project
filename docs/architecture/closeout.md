# Close-out

**Code:** `src/core/closeout.py, closeout_queue.py, src/closeout-driver/, src/closeout-buffer/, src/call-start-watcher/`

* `core/closeout.py` - the close-out driver (E-1). Built 2026-11-24 shipped off, run side by side with manual close-outs, turned on the same evening after three matching runs (ADR-0003). `--resume` continues a failed run.
* Two-stage design (2026-11-28): a 14-step critical path at hang-up and a deferred, idempotent queue (`core/closeout_queue.py`) for logging steps (ADR-0005).
* `closeout-buffer/` - incremental close-out chunks during a call, off the voice turn path.
* `call-start-watcher/` - notices a new call and writes pending start steps; shipped with its epicenter-open hook off.
* Chain close-out for calls and chat goes through `awareness_core_chat.commit` (see context packager, ADR-0013).

See also: [overview](overview.md), [decisions](../decisions/README.md).
