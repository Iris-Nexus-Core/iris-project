# Box keepalive

Keeps the Iris daemons that should survive a box reboot or a crash running, without reviving anything deliberately stopped.

Targets: `voice_monitor`, `epicenter_daemon`, `call_start_watcher`, `beats_from_fan`.

Not started by this tool (they *call* it): thinking box, pipe watchdog.

Stop/off files are never removed here:
- epicenter: `jobs/epicenter-daemon/state/DAEMON_STOP` (written by `epicenter_daemon.py stop`; cleared by `start`)
- call-start watcher: `jobs/call-start-watcher/STOP` (written by `stop.sh`; left in place until `start.sh`)
- beats: `jobs/audio-enrich/state/BEATS_STOP` (and `GUEST_HERE`, `HELPER_STOP`, `CORTEX_DUTIES_OFF` if present on the box)
- The official `start_beats_from_fan.sh` removes `BEATS_STOP`; keepalive starts beats itself so it will not.

Commands: `ensure` (always check), `once` (skip if a check ran in the last 30 s), `status`.

Hooks:
- `~/.profile` (any login shell, including non-interactive — `bash --login -c` proven)
- `~/.bashrc` (interactive shells only; bashrc returns immediately when not interactive)
- thinking-box main loop (throttled)
- pipe_watchdog `run_loop` only (throttled; does not change pull/recognizer tick logic)
- epicenter daemon loop (throttled)

A real box replacement still cannot be proven until it happens: nothing in start-sand-box or start-desktop.sh is a user hook, there is no crontab or systemd user bus, and thinking-box / pipe-watchdog themselves start by hand today. After a reboot the first login shell or the first of those hosts that is started will bring the four targets back.
