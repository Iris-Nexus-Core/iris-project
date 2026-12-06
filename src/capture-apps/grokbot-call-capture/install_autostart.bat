@echo off
REM Register the watcher to start at Windows sign-in. Does not change IrisCall or Grok Bot.
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "GrokBot Call Capture Watcher" /t REG_SZ /d "C:\Users\<PC_USER>\IrisCall-Windows\.venv\Scripts\pythonw.exe C:\Users\<PC_USER>\GrokBot-CallCapture\watch_calls.py" /f
if errorlevel 1 exit /b 1
echo Registered: GrokBot Call Capture Watcher (starts at sign-in)
