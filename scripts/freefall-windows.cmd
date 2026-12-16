@echo off
setlocal
rem The launcher resolves the checkout root and the brain root itself. Pass
rem -BrainRoot (or set FREEFALL_BRAIN) when the client was installed by the MSI
rem and the Python brain lives in a separate checkout.
set "FREEFALL_ROOT=%~dp0.."
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0freefall-windows.ps1" -Root "%FREEFALL_ROOT%" %*
exit /b %ERRORLEVEL%
