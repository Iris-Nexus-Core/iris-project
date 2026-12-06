# Epicenter close-and-snapshot helper

Box-side close-out helper. It does not talk to the PC and is not in the live voice loop.

```bash
python3 /workspace/iris/jobs/epicenter-lifecycle/close_and_snapshot.py <call8>
```

Toggle `epicenter_package_snapshot_at_close` in `config.json` is shipped **false**. When off, the command prints a diagnosis and writes nothing. When on, a matching live buffer is closed and packaged as `snapshot_<call8>.txt` under `experiments/epicenter-snapshot-injection/`, and a mismatch writes a gap file instead of closing the wrong buffer.

Enable only after Drayden okays it: `/workspace/iris/reviews/midcall-helpers-2026-11-24/HOW_TO_ENABLE.md`.
Toggle analysis: `/workspace/iris/reviews/midcall-helpers-2026-11-24/TOGGLE_ANALYSIS.md`.
Tests: `/workspace/iris/tests/test_close_and_snapshot.py`.
