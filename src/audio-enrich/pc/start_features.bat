@echo off
rem Iris audio (RAW mode since 2026-11-25 ~12:35 AM MST, Drayden's 12:31 AM override on call cab8967e):
rem capture the mic and send uncompressed 16 kHz mono int16 PCM (~256 kbps) through the token-protected audio door
rem and its own quick tunnel. No measurements on this PC; the box does all processing. Nothing is saved here.
rem Uses this folder's own .venv (not the call-capture venv). Stop with stop_features.bat.
rem 'Guest's here': guest_on.bat stops ALL sending (the box drops what it holds).
rem Old mode (measurements + Opus): .venv\Scripts\python.exe -B audio_features_pc.py --speech --serve --stream --tunnel
cd /d "%~dp0"
if exist STOP del STOP
start "iris-audio-raw" /min "%~dp0.venv\Scripts\python.exe" -B audio_features_pc.py --raw --tunnel
echo Started RAW. Status: features_status.log  Tunnel: cloudflared_doors.log
