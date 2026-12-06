# Plan: Give Call Capture Its Own Python Environment, Then Remove IrisCall
Drafted 2026-11-24 6:41 PM MST (call 83465010). Status: PLAN ONLY. Nothing executed.

## Purpose
Call capture (C:\Users\<PC_USER>\GrokBot-CallCapture) currently runs on IrisCall's Python environment and speech model. IrisCall cannot be deleted until capture stands on its own.

## Dependencies found (read-only check, 6:39 PM)
- Running processes on IrisCall's .venv: watch_calls.py (pythonw), capture_call.py, turn_watcher.py.
- Interpreter: Python 3.13.17 venv built from C:\Users\<PC_USER>\AppData\Local\Programs\Python\Python313 (system Python stays).
- Third-party packages capture imports: faster_whisper, numpy, sounddevice, comtypes. Everything else is standard library or capture's own modules.
- Hard-coded paths: watch_calls.py:41-42 (VENV_PYTHON, VENV_PYTHONW); capture_call.py:96, 100 (Whisper model at IrisCall-Windows\models) and 101 (VENV_PYTHON); start_capture.bat:4; start_watcher.bat:4; install_autostart.bat:3; the HKCU Run registry value "GrokBot Call Capture Watcher".
- call_detect.py:29 lists "iriscall-windows" as a detection name. It is not a path; it can stay or be removed (harmless either way).
- Older capture_call_v2/v3/v3_1/v3_2 copies also reference the path; they are not run, so they are noted but not changed.
- Startup folder: empty. Autostart is through the registry Run key only.

## Steps (all between calls, PC on, no call live)
1. Back up every file to be edited (.backup-<date>-pre-venv-move) and export the Run registry value.
2. Freeze the exact package versions: IrisCall .venv `pip freeze`, filtered to faster-whisper, numpy, sounddevice, comtypes and their dependencies (ctranslate2, tokenizers, onnxruntime, av, huggingface-hub, and others pulled in).
3. Create C:\Users\<PC_USER>\GrokBot-CallCapture\.venv from the same system Python 3.13 and install the pinned set. Needs internet; about 300 MB.
4. Copy (not move) the faster-whisper base.en model (141 MB) to C:\Users\<PC_USER>\GrokBot-CallCapture\models.
5. Edit the paths to the new venv and model folder (watch_calls.py, capture_call.py, start_capture.bat, start_watcher.bat, install_autostart.bat), and re-point the Run registry value.
6. Offline test with no call live: import check, a model load and a short test transcription, a dry run of capture_call.py on a short test clip, and watch_calls.py started and stopped once.
7. Stop the old watcher (only between calls), start the new one, confirm with Get-CimInstance that nothing runs from IrisCall-Windows any longer.
8. Live verification: one real call captured end to end on the new environment (audio, turns, hangup archive, box sync all present).
9. Only after step 8 passes, and with Drayden's go: delete C:\Users\<PC_USER>\IrisCall-Windows. The transcript safety zip already sits in %TEMP%\iriscall-memory-2026-11-24.zip; copy it to the box archive before deletion.
10. CHANGELOG entry; update the PC path notes.

## Risks and ordering
- Never during a live call. Stopping the watcher or capture mid-call loses that call's capture (standing rule: never restart capture mid-call).
- Version drift: an unpinned install could pull a newer faster-whisper or ctranslate2 that behaves differently. Pinning from the old venv avoids that.
- Disk: the new venv plus model copy adds about 450 MB until IrisCall is deleted, then net change is near zero.
- Reboot window: if the PC reboots between registry change and successful test, autostart points to the new venv. Keep the old one in place until step 8, so rollback is one registry value and five file restores.
- Rollback: restore the backups and the exported registry value; IrisCall is untouched until step 9.
- The key file (%USERPROFILE%\.iris) is not involved in capture and is not touched.
- Install approval: step 3 installs software on his PC, which needs Drayden's explicit go.
