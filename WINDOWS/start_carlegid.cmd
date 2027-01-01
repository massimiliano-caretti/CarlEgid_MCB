@echo off
rem Starts CarlEgid (engine + web interface) and opens the browser. Add -NoBrowser to skip it.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0support\carlegid.ps1" start %*
