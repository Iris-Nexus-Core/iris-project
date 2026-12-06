# Rolling-summary mid-call follower

Keeps the rolling-summary layers fresh during a live voice call, every ~10 spoken items (relay or reply). No model, no API.

- Source (read-only): `/workspace/voice-monitor/live-capture/day-*.jsonl` — the same feed the epicenter daemon tails.
- This job does not edit `jobs/epicenter-daemon/` or `core/epicenter.py`.
- Apply: `python3 ai-memory/rolling_layers.py update --call <id> --turns-file <this job's turns file>`, under `ai-memory/warm/rolling/.layers.lock` so close-out (`build_digest.py`) and this follower never write `hot/` at the same time.
- At call end it stops writing. The final official extract is close-out's job.
- Call id is read from the epicenter daemon's published state (call_id.json / state.json), `hot/epicenter.md` if live, a reconciled live-capture row, or a matching voice-calls file. Spoken items are held until an 8-hex id is known.
- Commands: `start | stop | status | once | run | replay`.
- Off switch: `rolling_follower.py stop` (writes `state/DAEMON_STOP`; box-keepalive will not restart it while that file is present).
- Auto-start: line in `~/.bashrc`, and a peer entry in `jobs/box-keepalive/ensure_daemons.py`.
- Tests: `cd jobs/rolling-follower && python3 -B -m unittest tests.test_follower`.
