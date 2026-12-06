#!/bin/bash
# runs the agreed suites; prints one line per suite
cd /workspace/iris
r(){ name=$1; shift; out=$( (cd "$WD" && timeout 600 "$@") 2>&1 ); rc=$?; last=$(echo "$out" | grep -E "^(Ran|OK|FAILED)" | tr '\n' ' '); echo "$name rc=$rc $last"; [ $rc -ne 0 ] && echo "$out" | grep -E "^(FAIL|ERROR):" | head -10; }
WD=/workspace/iris; r closeout_driver python3 -B -m unittest tests.test_closeout_driver
WD=/workspace/iris; r epicenter python3 -B -m unittest tests.test_epicenter
WD=/workspace/iris; r hot_cache python3 -B -m unittest tests.test_hot_cache
WD=/workspace/iris; r hot_overflow python3 -B -m unittest tests.test_hot_overflow
WD=/workspace/iris; r core_gate python3 -B -m unittest tests.test_core_gate
WD=/workspace/iris/jobs/epicenter-daemon; r epicenter_daemon python3 -B -m unittest discover -s tests
WD=/workspace/iris/jobs/freshness-gate; r freshness_gate python3 -B -m unittest discover -s tests
WD=/workspace/iris/jobs/box-keepalive; r ensure_daemons python3 -B -m unittest discover -s tests
WD=/workspace/iris/jobs/continuity; r continuity python3 -B -m unittest discover -s tests
WD=/workspace/iris/jobs/rolling-follower; r rolling_follower python3 -B -m unittest discover -s tests
WD=/workspace/iris/jobs/voice-ownership; r voice_ownership python3 -B -m unittest tests.test_voice_ownership
WD=/workspace/iris/jobs/voice-ownership; r shadow_pipeline python3 -B -m unittest tests.test_shadow_pipeline
WD=/workspace/iris/jobs/voice-ownership; r levers python3 -B -m unittest tests.test_levers
WD=/workspace/iris/jobs/voice-ownership; r guardrails_loadtime python3 -B -m unittest tests.test_guardrails_loadtime
WD=/workspace/iris/jobs/voice-ownership; r cortex python3 -B -m unittest context_cortex.tests.test_cortex
WD=/workspace/iris/jobs/voice-ownership; r qwen_closeout_shadow_unit python3 -B -m unittest context_cortex.tests.test_qwen_closeout_shadow
[ -d /workspace/iris/jobs/voice-ownership/live_cortex/tests ] && { WD=/workspace/iris/jobs/voice-ownership; r live_cortex python3 -B -m unittest discover -s live_cortex/tests -t .; }
WD=/workspace/iris; r session_timeline_check python3 -B core/session_timeline.py check
WD=/workspace/iris; r hot_tables_check python3 -B core/hot_tables.py check
