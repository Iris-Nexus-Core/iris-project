# Self-heal

**Code:** `src/self-heal/, src/box-keepalive/`

* `self-heal/` - gated loop for fixing Iris's own setup: record the fault and evidence, state the proposed change in plain words, ask, and only then apply. Staging examples under `staging/` keep original and patched copies side by side.
* `box-keepalive/` - restarts daemons that should survive a crash or reboot, never ones deliberately stopped (stop files are honoured; patched 2026-11-29 to respect holds).

See also: [overview](overview.md), [decisions](../decisions/README.md).
