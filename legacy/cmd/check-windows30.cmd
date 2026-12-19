@echo off
setlocal
cd /d "%~dp0"
echo Keep this console active. Move the pointer over the console, outside both test windows.
"runtime\python.exe" -X utf8 scripts\check_windows30.py
if errorlevel 1 echo Test not passed.
pause
