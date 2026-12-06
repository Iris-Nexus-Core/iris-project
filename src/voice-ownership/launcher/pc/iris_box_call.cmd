@echo off
rem Iris voice loop: open call capture on this PC and start the loop on the box. "iris_box_call.cmd stop" ends it.
rem Iris speaks back through pc_host (the 2026-12-01 version) on the default output device. Built 2026-12-01.
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" (set PY="%~dp0.venv\Scripts\python.exe") else (set PY=python)
%PY% -B iris_box_call.py %*
timeout /t 5 >nul
