@echo off
rem Text-uplink relay: manual start only. No autostart. Text only (no mic, no audio).
rem Requires the PC to stay on while a phone uses the link.
cd /d "%~dp0"
start "" "C:\Users\<PC_USER>\AppData\Local\Programs\Python\Python313\pythonw.exe" "%~dp0pc_relay.py" --tunnel --log-file "%~dp0relay_status.log" %*
echo Relay starting. Tunnel URL appears in text_tunnel_url.txt within about 30 seconds.
