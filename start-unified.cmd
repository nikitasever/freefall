@echo off
setlocal
cd /d "%~dp0"
set FREEFALL_UNIFIED_START=1
set FREEFALL_DIRECT_START=1
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "scripts\start-local.ps1" %*
exit /b %ERRORLEVEL%
