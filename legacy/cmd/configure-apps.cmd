@echo off
cd /d "%~dp0"
"runtime\python.exe" -X utf8 scripts\configure_apps.py
if errorlevel 1 pause
