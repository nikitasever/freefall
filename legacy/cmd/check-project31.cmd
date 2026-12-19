@echo off
setlocal
cd /d "%~dp0"
echo Keep this console active and the pointer still.
"runtime\python.exe" -X utf8 scripts\check_project31.py
if errorlevel 1 echo Test not passed.
pause
