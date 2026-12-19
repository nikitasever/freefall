@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "scripts\start-local.ps1" %*
exit /b %ERRORLEVEL%
