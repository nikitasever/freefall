@echo off
setlocal
cd /d "%~dp0"
for %%p in (economy balanced turbo) do (
set "FREEFALL_SPEED=%%p"
"runtime\python.exe" -I -X utf8 scripts\benchmark355.py
)
pause
