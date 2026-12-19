@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" goto deps
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -m venv .venv
) else (
  py -3.12 -m venv .venv
)
if errorlevel 1 goto failed
:deps
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e ".[voice,background]"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 goto failed
>".venv\v22.ready" echo v22
echo Ready. Start with start-v22.cmd
call diagnose-v22.cmd
if errorlevel 1 echo Check voice devices. Text mode can still be used.
exit /b 0
:failed
echo Setup failed. Check Python 3.12 x64 and network access.
pause
exit /b 1
