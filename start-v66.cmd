@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "FREEFALL_SPEED=turbo"
call start-unified.cmd %*
if errorlevel 1 pause
