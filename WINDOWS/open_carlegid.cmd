@echo off
rem Starts CarlEgid when needed and opens it in an app window (Chrome or Edge), else the default browser.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0support\carlegid.ps1" open
