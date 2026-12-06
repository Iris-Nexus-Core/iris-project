# Thread holder demon (Daemon-First Continuity, Dec 5, 2026)

Spec: /workspace/iris/ai-memory/design/Daemon_First_Continuity_2026-12-05.md. Go-ahead: Drayden, call 06754e34, 3:54 PM MST.

Start:  python3 /workspace/iris/jobs/thread-holder/watchdog.py start   (watchdog starts and guards the demon)
Stop:   python3 /workspace/iris/jobs/thread-holder/watchdog.py stop    (watchdog first, then graceful demon flush)
Status: python3 watchdog.py status | python3 thread_holder.py status
Force recycle: touch state/RECYCLE_NOW
Self-review: python3 thread_holder.py self-review --dry-run [--test-copy] | --commit-pending (run from Iris's own turn)

Files: thread_holder.py (demon), watchdog.py, warm_thread.py, weighted_bridge.py, mirror.py, self_review.py, common.py
Outputs: warm/ (warm_thread.jsonl, _meta.json, _view.md), state/ (flush.json, wal.jsonl, heartbeat, pids),
logs/, mirror-stage/ (+ MANIFEST.sha256), self_review/.
Processes do not survive a box replacement (no cron/routine by design); rerun `watchdog.py start`.
Read-only on the chain, packet, epicenter, chat archive and bookmark; the only chain write is the weekly
self-review through awareness_core_chat receive -> commit.

Retrospective weights (Dec 5, 2026): warm/retro_weights.json is Iris's overlay of retrospective significance
(0.0-1.0 + reason tags), keyed by line key + text_sha. warm_thread.build() merges it into weight["retro"] on every
rebuild; landing weight fields are never changed, and a text_sha mismatch is skipped. Test: python3 tests/test_retro_overlay.py.
Report: RETRO_SEED_REPORT_2026-12-05.md. Judgment spec: /workspace/iris/jobs/retro-seed-2026-12-05/seeds_spec.txt.


## Part of the Awareness Core (2026-12-05, about 5:29 PM MST)

