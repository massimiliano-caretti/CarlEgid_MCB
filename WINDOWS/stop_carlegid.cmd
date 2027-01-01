@echo off
rem Stops CarlEgid (interface and engine) using the PIDs in <data_dir>\run\.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0support\carlegid.ps1" stop
