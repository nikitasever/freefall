@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto setup
if exist ".venv\v22.ready" goto launch
:setup
call install-v22.cmd
if errorlevel 1 exit /b 1
:launch
set "FREEFALL_TIMINGS=1"
set "PYTHONUTF8=1"
call start-unified.cmd %*
