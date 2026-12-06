# Epicenter daemon

Keeps `ai-memory/hot/epicenter.md` fresh every exchange during a live voice call. No LLM, no API, no network.
Full description: `core/epicenter_README.md`, section "Automatic per-turn refresh".

- Source: `/workspace/voice-monitor/live-capture/day-*.jsonl` (read-only; written by voice_monitor.py within seconds of each relay/reply).
- Apply: `epicenter.py` functions under its lock (same trim/redact/evict/cap as `turn`/`reply`).
- Commands: `start | stop | status | once | set-call <8hex> | run`.
- State: `state/` (cursor, segment, heartbeat, `call_id.json`). Log: `logs/daemon.log` (ids and counts only).
- Auto-start: line in `~/.bashrc` (backup `~/.bashrc.backup-2026-11-27-2043-pre-epicenter-daemon`).
- Env overrides (tests): EPICD_CAPTURE_DIR, EPICD_STATE_DIR, EPICD_LOG_DIR, EPICD_VOICE_DIRS, EPICD_POLL, EPICD_SEED, EPICD_GAP_S, EPICD_END_WAIT_S, EPICD_KEEPALIVE_S, plus the EPICENTER_* overrides.
- Tests: `cd jobs/epicenter-daemon && python3 -B -m unittest tests.test_epicenter_daemon`.
- Off switch: `epicenter_daemon.py stop` (and remove the `.bashrc` line to stop auto-start).

Closed hang-up copies (2026-11-27, call 71ad9f5e): written in close_buffer, under the epicenter lock, before a new segment can start_call.
- Dated, never overwritten: `ai-memory/hot/epicenter_closed/<call8>_<YYYY-MM-DD-HHMMSS>.md`
- Pointer: `ai-memory/hot/epicenter_closed/LATEST`
- Readable latest copy: `ai-memory/hot/epicenter_closed/latest.md`
A new segment waits if that dated copy is not on disk yet. Env: `EPICD_CLOSED_DIR`.
