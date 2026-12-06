@echo off
rem 'Start on call open' hook for OwnedAppCaptureSource.windows: writes CALL_OPEN (text only, no audio).
rem Matters only when require_call_open is true in iris_capture_config.json; the box selector still has to say accepting.
"%~dp0.venv\Scripts\python.exe" -B "%~dp0iris_capture_app.py" call-open
