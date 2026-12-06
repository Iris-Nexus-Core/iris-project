@echo off
cd /d "%~dp0"
if exist STOP del /q STOP
"%USERPROFILE%\IrisCall-Windows\.venv\Scripts\python.exe" capture_call.py
