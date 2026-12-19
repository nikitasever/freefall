@echo off
setlocal
cd /d "%~dp0"
"runtime\python.exe" -I -X utf8 scripts\preferences51.py
if errorlevel 1 pause
