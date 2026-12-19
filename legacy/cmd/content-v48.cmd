@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
"runtime\python.exe" -I -X utf8 scripts\publish-local48.py %*
set "status=%errorlevel%"
if "%~1"=="" pause
exit /b %status%
