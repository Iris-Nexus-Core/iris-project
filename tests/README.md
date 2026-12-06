# Tests

Top-level tests for `src/core` and shared modules live here. Subsystem tests stay beside their code in `src/<subsystem>/tests/` because they locate their module by relative path; moving them would break that until the code is repackaged.

Run everything: `scripts/run_tests.sh`. Run one subsystem: `scripts/run_tests.sh src/epicenter-daemon`.

Many tests build a temporary production-shaped tree and set `IRIS_PROJECT_ROOT`, `EPICENTER_PATH`, `API_LOOP_DIR` and similar variables so they never touch live state (ADR-0011). Some still expect the production layout and will fail in a bare checkout; that is a known gap, not a regression.

Test locations: `tests/`, and `src/*/tests/` for android-text-uplink, android-window, anti-interruption-toggle, audio-cortex (and owned-apps, text-channel), audio-enrich, audio-supervisor, base-agent, box-keepalive, call-start-watcher, capture-apps/voice-monitor, closeout-buffer, conduct-eval, continuity, epicenter-daemon, freshness-gate, iris-integration, multi-instance, roadmap-sweep, rolling-follower, self-heal, thread-holder, voice-ownership (and context_cortex, live_cortex).

Fixture data in tests (example.com addresses, 555 phone numbers, `sk-sentinel-...` style keys, `hunter2`) is deliberately fake and exists to prove redaction works; it is allow-listed in `scripts/secret_scan.py`.
