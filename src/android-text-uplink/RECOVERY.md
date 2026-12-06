# Text uplink (Android stage 1): startup / recovery

Written Thursday, November 19, 2026, 4:18 to 4:24 PM MST (Drayden asked on call 6bf3be16).
Manual only. **No autostart, scheduled task or service is registered** (standing design choice).

## Run order (always box first, then PC)
1. **Box:** `box/recover_box_side.sh` (`--check` = report only).
   Starts `box/text_watcher.py` if it is not running (nohup, log `box/text_watcher.log`, pid `box/text_watcher.pid`).
   The watcher must be listening BEFORE the relay announces: on start it only looks back 60 s, and the sealed
   box message is valid for 5 minutes.
2. **PC:** `C:\Users\<PC_USER>\GrokBot-CallCapture\text-uplink\recover_text_relay.bat` (or `.ps1`),
   `-Check` = report only, `-Force` = restart even if healthy.
   If stale/down: STOP, then kill only the relay PID from `relay.pid` and only cloudflared processes whose command
   line has `127.0.0.1:8778` (the audio pipe's cloudflared on 8767 is never touched), then `start_text_relay.bat`,
   then waits up to 45 s for `sealed start announced` (+15 s for `box receiver connected`) and prints the new
   status lines with the tunnel host hidden.
3. **Automatic:** the watcher unseals the box message and starts `box/text_receiver.py` for the new relay session.
   Confirm with `box/recover_box_side.sh --check` (exit 0) or `recover_text_relay.bat -Check` (exit 0).

## Which case needs what
| What happened | Box script | PC script |
|---|---|---|
| PC rebooted / forced update | (check only; watcher still up) | `recover_text_relay.bat` (relay is down -> restarts) |
| PC slept without a clean stop | check | `recover_text_relay.bat`; if it says "healthy but box receiver NOT connected", add `-Force` |
| Box reset / GrokBot app update (1.2.3) | `recover_box_side.sh` (starts the watcher) | `recover_text_relay.bat -Force` (the old announcement is too old to be picked up) |
| Box says the receiver "gave up after 120 s" | nothing to fix on the box | `recover_text_relay.bat -Force`: the restart re-announces and the watcher starts a fresh receiver |

Why `-Force` for the last two: the relay announces the box URL only once, at start. A receiver started with
`--exit-when-done` gives up after 120 s without a connection, and the watcher only starts a new one on a new
announcement. Restarting the relay is the re-announce.

## Safety rules built in
- Box script never deletes `WATCHER_OFF` or `RECEIVER_OFF`; it reports them and exits 2 (remove by hand if the link
  should run). It kills a receiver only if its own log says it is exiting while the process lingers.
- Neither script prints the tunnel URL, tokens, or receiver command lines. Neither installs anything.
- The PC script's tunnel test is a GET to an unknown path that must come back as the relay's own 404; it is not
  logged or counted by the relay.
- Timestamps: fixed Arizona time UTC-7, no DST (box: `TZ=MST7`; PC: `[DateTime]::UtcNow.AddHours(-7)`); the Python
  side already uses the `textlink_common.py` fallback.
- Exit codes (both): 0 OK and receiver connected; 3 relay/watcher fine but no connected receiver; 2 off switch (box) or
  not healthy (PC `-Check`); 1 error.

## If Drayden later approves an autostart (NOT done)
- PC: Task Scheduler, "At log on" of <PC_USER>, action `C:\Users\<PC_USER>\GrokBot-CallCapture\text-uplink\recover_text_relay.bat -Force`
  (with an argument, so it does not pause), delay 1 minute for the network; or a shortcut to it in `shell:startup`.
  Remove by deleting the task or shortcut. Sleep/wake has no simple trigger; a "On workstation unlock" task running
  the script without `-Force` would restart it only if stale.
- Box: a Grok Bot routine that runs `box/recover_box_side.sh` (it is idempotent). The box keeps processes across turns,
  so this is only needed after a box reset.
- Either needs his explicit go first.
