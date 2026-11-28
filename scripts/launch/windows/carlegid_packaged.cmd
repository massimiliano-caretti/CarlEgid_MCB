@echo off
rem =====================================================================
rem  The `carlegid` command of a winget install (scripts\install\winget): the release tree stays where winget
rem  unpacked it; CarlEgid's Python environment, data and local settings live in CARLEGID_STATE
rem  (default %LOCALAPPDATA%\CarlEgid), so an upgrade or an uninstall never touches them.
rem  First run: asks before installing the hash-locked Python packages (requirements\engine.hashes.txt, pip
rem  --require-hashes) into CARLEGID_STATE\venv; no answer (no terminal) = nothing is installed. No model is downloaded.
rem  Then runs the terminal client: carlegid open | start | stop | status | ask | chat | doctor ...
rem =====================================================================
setlocal EnableExtensions
for %%I in ("%~dp0..\..\..") do set "CARLEGID_HOME=%%~fI"
rem Run through winget's link (WinGet\Links\carlegid): the release tree is where the link points
if not exist "%CARLEGID_HOME%\engine\launch.py" for /f "usebackq delims=" %%T in (`powershell -NoProfile -Command "(Get-Item -LiteralPath '%~f0').Target"`) do for %%I in ("%%~dpT..\..\..") do set "CARLEGID_HOME=%%~fI"
if not exist "%CARLEGID_HOME%\engine\launch.py" (
    echo The CarlEgid release folder was not found next to %~f0. 1>&2
    exit /b 1
)
if not defined CARLEGID_STATE set "CARLEGID_STATE=%LOCALAPPDATA%\CarlEgid"
set "VENV=%CARLEGID_STATE%\venv"
if not exist "%VENV%\Scripts\python.exe" call :setup || exit /b 1
if not defined CARLEGID_LOCAL_CONFIG set "CARLEGID_LOCAL_CONFIG=%CARLEGID_STATE%\settings.local.yaml"
if not exist "%CARLEGID_LOCAL_CONFIG%" call :settings
set "CARLEGID_PYTHON=%VENV%\Scripts\python.exe"
set "PYTHONPATH=%CARLEGID_HOME%\integrations\cli;%PYTHONPATH%"
"%CARLEGID_PYTHON%" -m carlegid_cli %*
exit /b %ERRORLEVEL%

:setup
echo CarlEgid's Python packages are not installed yet.
echo They come from the Python Package Index, each checked against its locked SHA-256, into:
echo   %VENV%
set "ANSWER="
set /p "ANSWER=Install them now? [y/N] "
if /i not "%ANSWER%"=="y" (
    echo Nothing installed. Run carlegid again when you want to install them.
    exit /b 1
)
set "BASE_PYTHON=py -3.12"
where py >nul 2>nul || set "BASE_PYTHON=python"
%BASE_PYTHON% -m venv "%VENV%" || exit /b 1
"%VENV%\Scripts\python.exe" -m pip install --require-hashes --no-deps -r "%CARLEGID_HOME%\requirements\engine.hashes.txt" || exit /b 1
exit /b 0

:settings
rem The data folder outside the install folder (forward slashes: a YAML string without escapes)
if not exist "%CARLEGID_STATE%" mkdir "%CARLEGID_STATE%"
set "DATA=%CARLEGID_STATE%\data"
> "%CARLEGID_LOCAL_CONFIG%" echo # CarlEgid's local settings of this computer (written once by carlegid_packaged.cmd; yours to edit)
>> "%CARLEGID_LOCAL_CONFIG%" echo paths:
>> "%CARLEGID_LOCAL_CONFIG%" echo   data_dir: "%DATA:\=/%"
exit /b 0
