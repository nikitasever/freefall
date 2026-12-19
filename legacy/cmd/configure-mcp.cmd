@echo off
setlocal
cd /d "%~dp0"
"runtime\python.exe" -I -X utf8 scripts\mcp38.py configure
if errorlevel 1 exit /b 1
start "" "MCP-config"
