@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -m pip install "onnxruntime>=1.20,<2" "numpy>=1.26,<3"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" scripts\install_photos.py
if errorlevel 1 goto failed
echo Ready: /photos
pause
exit /b 0
:failed
echo Install background first and check your connection.
pause
exit /b 1
