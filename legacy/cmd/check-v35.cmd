@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
"runtime\python.exe" -I -X utf8 scripts\check35.py
pause
if errorlevel 1 pause
