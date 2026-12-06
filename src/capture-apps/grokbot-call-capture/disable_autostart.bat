@echo off
REM Stop the watcher and remove the sign-in entry. Leaves a running capture alone.
echo stop> "%~dp0WATCH_STOP"
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "GrokBot Call Capture Watcher" /f
echo Auto-start disabled. A capture already in progress was left running.
