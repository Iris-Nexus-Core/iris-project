# Anti-interruption scaffold toggle (2026-11-18)

Requested by Drayden, voice call 2de6b802, 9:25 AM MST; set OFF per his 9:26 AM MST follow-up.

Switch: /workspace/iris/config/anti_interruption_scaffold.json
Key:    anti_interruption_scaffold.enabled   (currently false)
Env:    ANTI_INTERRUPTION_SCAFFOLD_ENABLED=1|0 (wins over the file); ANTI_INTERRUPTION_SCAFFOLD_CONFIG=<path>
Flip:   edit "enabled" to true/false. Read fresh on every call; no restart. Missing file = enabled.

Gated (code kept in place; one `if not scaffold_toggle.enabled()` branch each):
- voice-agent/src/voice_agent/triage/queue.py   TriageQueue.poll -> _poll_scaffold_off (no grace, tool tails, one-per-opening, scorer deferral)
- jobs/base-agent/pinned_layer.py              candidates/pin skipped (show/status/clear work)
- jobs/base-agent/interruption_pass.py         record/confirm/miss/seed skipped (status works)
- jobs/base-agent/stall_rule.py                scan/watch feed nothing; CLI scan/watch skipped
- jobs/base-agent/staged-stall-rule/{stall_rule,stall_watch_pc}.py   same (PC copy, pending)
- silence-threshold/src/silence_gate.py        load_config -> disabled; trim_clip pass-through; HoldLog writes nothing
      UpdateQueue.poll_unprompted (no design pause, no on-request parking), may_speak design pause,
      StallRule.compose + Conduct.stall (no statement), Conduct.route (no slot; held for next seam)
- jobs/iris-integration/iris_integration/hold.py  I1 setup-not-a-seam; stall.py arrival_window

Not gated (stay on): no_interrupt.may_emit / mid_turn_emit_allowed / Conduct.emit mid-turn refusal (BH-20),
cut_off/replay/Frozen/SpokenTurn guards and iris_integration/replay.py (restate on cut-off), I2 repair lock.

they find the master by searching config/ in parent folders).
Tests: tests/test_scaffold_toggle.py (12). Results: test-results/. Verify: tools/verify_off.py.
Backups: see BACKUP_DIR.txt. PC copies: /workspace/iris/pending-pc/anti-interruption-toggle/ (not pushed).
