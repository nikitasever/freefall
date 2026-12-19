@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%cd%\src"
if not defined FREEFALL_PROVIDER if defined GEMINI_API_KEY set "FREEFALL_PROVIDER=gemini:gemini-3.5-flash-lite"
if not defined FREEFALL_PROVIDER if defined OPENAI_API_KEY set "FREEFALL_PROVIDER=openai:gpt-5.4-mini"
".venv\Scripts\python.exe" scripts\vm_guest.py
if errorlevel 1 pause
