@echo off
setlocal
cd /d "%~dp0"
echo Keep the mouse still and do not switch windows.
"runtime\python.exe" -X utf8 scripts\check_project25.py
if errorlevel 1 echo Test not passed.
pause
