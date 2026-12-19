@echo off
setlocal
cd /d "%~dp0"
"runtime\python.exe" -I -X utf8 scripts\configure39.py
if errorlevel 1 pause
