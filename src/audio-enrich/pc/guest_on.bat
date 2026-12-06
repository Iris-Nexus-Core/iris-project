@echo off
rem Guest's here: pause the Iris speech layer (ambient keeps running). Plain flag, no voiceprint.
type nul > "%~dp0GUEST_HERE"
echo Speech layer paused (GUEST_HERE set). Run guest_off.bat to resume.
