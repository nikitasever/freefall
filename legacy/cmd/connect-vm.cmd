@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -File "scripts\connect-vm.ps1"
pause
