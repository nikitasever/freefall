@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "FREEFALL_SPEED=turbo"
set "FREEFALL_DRIVE_START=1"
set "FREEFALL_PROVIDER=gemini:gemini-3.5-flash-lite"
set "FREEFALL_LIVE_PROVIDER=gemini-live:gemini-4-live"
set "FREEFALL_DECIDER=local"
call start-unified.cmd %*
if errorlevel 1 pause
