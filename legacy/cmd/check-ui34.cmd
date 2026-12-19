@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "scripts\check-ui22.ps1"
if errorlevel 1 goto failed
echo Keep this console active and the pointer outside the test windows.
"runtime\python.exe" -X utf8 scripts\check_windows30.py
if errorlevel 1 goto failed
echo PASS
pause
exit /b 0
:failed
echo Check failed. See the messages above.
pause
exit /b 1
