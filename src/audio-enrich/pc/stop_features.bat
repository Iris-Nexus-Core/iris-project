@echo off
cd /d "%~dp0"
type nul > STOP
echo Stop requested (exits within a second or two; its tunnel closes with it).
