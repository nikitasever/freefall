@echo off
setlocal
set "FREEFALL_ROOT=%~dp0.."
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0freefall-windows.ps1" -Root "%FREEFALL_ROOT%"
exit /b %ERRORLEVEL%
