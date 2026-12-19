@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
"runtime\python.exe" -I -X utf8 scripts\background49.py %*
if errorlevel 1 pause
