# Audio supervisor (box)

Built Nov 27, 2026 (9:58–10:25 PM MST) at Drayden's direction on voice call 488d4e67. **Status: ACTIVE on the box. The PC changes are staged, not applied.**

- Program: `audio_supervisor.py` (`run` | `once` | `status`). Config: `/workspace/iris/config/audio_supervisor.json`. Setting `enabled: false` makes it observe-only.
- Start: `start_audio_supervisor.sh`. Box-keepalive target `audio_supervisor` restarts it if it stops.
- Stop: create `state/SUPERVISOR_STOP`. Keepalive and the start script respect it; nothing removes it.
- Live status: `/dev/shm/iris-audio/audio_supervisor_status.json`. State: `state/supervisor_state.json`. Log: `logs/supervisor.log`.
- Alerts: `/workspace/iris/alerts/active/audio_pipe_sup_<stamp>_<component>.json` (RED). Each one is also recorded in `alerts.log` and `call_open.txt`, and in `alerts/status.json` as `active_red` and `supervisor_red`.
- Tests: `tests/test_supervisor.py` (15 unit tests), `tests/test_real_processes.py` (decoy kill tests), `tests/test_helper_channel.py` (staged PC helper).
- Staged PC files: `staged-pc/`, copied to `C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\supervisor-stage\`. Apply them with `apply_supervisor_stage.ps1` (it refuses while CALL_OPEN exists).
