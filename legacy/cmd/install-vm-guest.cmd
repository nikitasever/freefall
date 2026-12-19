@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip install -e "." pywinauto==0.6.9 psutil==7.2.2
if errorlevel 1 goto failed
echo Ready. Start start-vm-guest.cmd inside the guest.
pause
exit /b 0
:failed
echo Check Python 3.12 x64 and dependencies.
pause
exit /b 1
