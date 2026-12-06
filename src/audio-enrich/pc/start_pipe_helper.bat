@echo off
rem Always-on helper: listens for sealed start/status commands from Iris's computer
rem and launches start_features.bat when asked. Installed as a logon scheduled task
rem by install_pipe_helper.ps1. Built 2026-11-27, call 7af6abd8.
cd /d "%~dp0"
if exist HELPER_STOP del HELPER_STOP
start "iris-audio-pipe-helper" /min "%~dp0.venv\Scripts\python.exe" -B pipe_helper.py
echo Started pipe helper. Log: pipe_helper.log
