@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
"runtime\python.exe" -I -X utf8 scripts\setup22.py --manage
if errorlevel 1 pause
