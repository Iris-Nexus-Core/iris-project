@echo off
rem Stops only the text-uplink relay (writes STOP; the relay exits within 1 s and stops its own cloudflared).
rem Does not touch the audio pipe, capture_call.py, the call capture, or any other process.
cd /d "%~dp0"
echo stop> "%~dp0STOP"
echo STOP written.
