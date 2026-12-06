@echo off
rem Text-uplink relay recovery (manual; no autostart). Run the box script first. See RECOVERY.md.
rem   recover_text_relay.bat          restart only if stale/down
rem   recover_text_relay.bat -Check   report only
rem   recover_text_relay.bat -Force   restart even if healthy (after a box reset / receiver gave up)
rem -ExecutionPolicy Bypass applies to this one run only; no setting is changed.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0recover_text_relay.ps1" %*
set RC=%ERRORLEVEL%
if "%~1"=="" pause
exit /b %RC%
