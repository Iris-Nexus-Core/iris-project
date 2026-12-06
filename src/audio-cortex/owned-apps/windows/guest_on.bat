@echo off
rem Guest's here: the capture app closes the mic and loopback and sends nothing. Plain flag, no voiceprint.
type nul > "%~dp0GUEST_HERE"
echo Iris capture paused (GUEST_HERE set). Run guest_off.bat to resume.
