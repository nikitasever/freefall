@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
"runtime\python.exe" -I -B -X utf8 scripts\recovery43.py notepad
pause
