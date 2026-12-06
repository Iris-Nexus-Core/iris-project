@echo off
cd /d "%~dp0"
if exist WATCH_STOP del WATCH_STOP
start "" "%USERPROFILE%\IrisCall-Windows\.venv\Scripts\pythonw.exe" "%~dp0watch_calls.py"
echo Watcher started.
