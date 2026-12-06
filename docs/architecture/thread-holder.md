# Thread holder

**Code:** `src/thread-holder/`

A guarded daemon (`thread_holder.py` + `watchdog.py`) that keeps the warm thread: a live, append-only, weighted record of both sides of every exchange.

* Intake every 1 s by byte cursor from the live capture, with a write-ahead log (`intake` -> append + fsync -> `done` -> cursor) so a crash re-lands rows idempotently.
* Each line is weighted on landing with `core/importance.py`; a bounded retrospective overlay can add significance without changing landing weights.
* `mirror.py` stages an off-box mirror with a SHA-256 manifest; `self_review.py` runs a weekly self-review whose only chain write goes through receive -> commit.
* Read-only on the chain, packet, epicenter and chat archive. No cron by design; restart with `watchdog.py start` after a box replacement.
Warm-thread contents are data and are not in this repo.

See also: [overview](overview.md), [decisions](../decisions/README.md).
