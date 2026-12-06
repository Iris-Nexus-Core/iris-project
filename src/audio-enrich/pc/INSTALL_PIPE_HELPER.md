# Install the audio-pipe helper on Drayden's PC

Staged 2026-11-27, about 4:58 PM MST, voice call 7af6abd8. The PC was offline when this was written, so nothing on the PC has been changed yet.

**Honest limit:** a powered-off PC cannot be started remotely. The helper only works while the PC is on and Drayden is logged in. The box can send a sealed `start` command as soon as the PC and helper are up.

PC folder: `C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features`

## Files to copy from the box (new files, plus the already-staged doors.py)

From `/workspace/iris/jobs/audio-enrich/pc/`:

- `pipe_helper.py` (new)
- `pipe_control.py` (new)
- `start_pipe_helper.bat` (new)
- `install_pipe_helper.ps1` (new)
- `doors.py` (already staged with `ping_timeout=60` at 4:54 PM; not deployed yet)

Do not overwrite `features_token.txt`. `start_features.bat` should already be on the PC from the November 25 raw-mode install; the helper launches that same bat.

## When the PC is online

On the box, in the agent that can reach Drayden's PC (Cursor machine Shell / CopyFromBox), after ListMachines:

1. Confirm the machine is reachable and the audio-features folder exists.
2. Back up the PC `doors.py` first, then copy the staged files over:

```text
# machineId = the id ListMachines returns for Drayden's PC
# box -> PC (CopyFromBox), destination:
#   C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\

# Copy these box paths:
#   /workspace/iris/jobs/audio-enrich/pc/pipe_helper.py
#   /workspace/iris/jobs/audio-enrich/pc/pipe_control.py
#   /workspace/iris/jobs/audio-enrich/pc/start_pipe_helper.bat
#   /workspace/iris/jobs/audio-enrich/pc/install_pipe_helper.ps1
#   /workspace/iris/jobs/audio-enrich/pc/doors.py
```

3. Then run this one-time install on the PC (as Drayden), which backs up `doors.py` again, checks `ping_timeout=60`, and registers a logon scheduled task `IrisAudioPipeHelper` that also starts the helper now:

```text
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\install_pipe_helper.ps1
```

Equivalent machine Shell:

```text
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\install_pipe_helper.ps1
```

4. Check `C:\Users\<PC_USER>\GrokBot-CallCapture\audio-features\pipe_helper.log` for `helper listening for sealed start/status commands`.

The install is one-time. After that, logon starts the helper, and the box watchdog sends sealed `start` / `status` on its own when a call opens or when audio drops during a call.
