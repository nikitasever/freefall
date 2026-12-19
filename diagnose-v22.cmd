@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%\src"
if not exist ".venv\Scripts\python.exe" (
  echo Run install-v22.cmd first.
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\diagnose22.ps1" %*
set "status=%errorlevel%"
if not defined FREEFALL_NO_PAUSE pause
exit /b %status%
