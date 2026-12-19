@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
call start-unified.cmd %*
if errorlevel 1 pause
