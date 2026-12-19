@echo off
setlocal
cd /d "%~dp0.."
echo Sends one synthetic voice clip to Gemini Live. API charges may apply.
echo No microphone, screen capture, clicks or app launches.
choice /C YN /M "Run the test"
if not "%ERRORLEVEL%"=="1" exit /b 0
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\start-local.ps1" -Probe
set "result=%ERRORLEVEL%"
pause
exit /b %result%
