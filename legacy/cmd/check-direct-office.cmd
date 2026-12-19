@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%cd%\src"
"runtime\python.exe" -X utf8 scripts\check_direct_office.py %*
if errorlevel 1 (echo CHECK FAILED) else (echo CHECK PASSED)
pause
