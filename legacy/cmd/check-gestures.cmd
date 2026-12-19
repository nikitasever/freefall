@echo off
setlocal
cd /d "%~dp0"
echo Please keep the mouse still during the check.
"runtime\python.exe" -X utf8 scripts\check_gestures17.py
if errorlevel 1 echo Test not passed.
pause
