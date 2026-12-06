@echo off
rem Guest has left: resume the Iris speech layer.
if exist "%~dp0GUEST_HERE" del "%~dp0GUEST_HERE"
echo Speech layer resumed (GUEST_HERE removed).
