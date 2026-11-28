@echo off
rem Windows: double-click to install CarlEgid (one question, then everything; run it again to repair).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install\bootstrap.ps1" %*
echo.
pause
