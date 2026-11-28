# =====================================================================
#  CarlEgid on Windows: start, stop, open or status, through the Python launcher (python -m engine.launch).
#  Usage:  powershell -ExecutionPolicy Bypass -File scripts\launch\windows\carlegid.ps1 [start|stop|open|status] [-NoBrowser]
#  The .cmd files next to this script are double-clickable shortcuts for the same commands.
#  Python: CARLEGID_PYTHON when set, else the conda environment "chatbot_llm" in the usual places
#  (miniforge3, mambaforge, miniconda3, anaconda3 in the user folder or in %LOCALAPPDATA%), else the "py" launcher
#  or the python of the PATH. CARLEGID_CONFIG selects another configuration file, as on Linux.
# =====================================================================
param(
    [Parameter(Position = 0)][ValidateSet("start", "stop", "open", "status")][string]$Command = "open",
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$Project = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path   # scripts\launch\windows -> the repository root

function Find-CarlEgidPython {
    if ($env:CARLEGID_PYTHON -and (Test-Path $env:CARLEGID_PYTHON)) { return @($env:CARLEGID_PYTHON) }
    $pointer = Join-Path $Project ".carlegid-python"           # the installer's choice (scripts\install\setup_carlegid.py)
    if (Test-Path $pointer) {
        $chosen = (Get-Content -LiteralPath $pointer -TotalCount 1).Trim()
        if ($chosen -and (Test-Path $chosen)) { return @($chosen) }
    }
    foreach ($base in @("$env:USERPROFILE\miniforge3", "$env:USERPROFILE\mambaforge", "$env:USERPROFILE\miniconda3",
                        "$env:USERPROFILE\anaconda3", "$env:LOCALAPPDATA\miniforge3", "$env:LOCALAPPDATA\miniconda3",
                        "$env:ProgramData\miniforge3", "$env:ProgramData\miniconda3")) {
        $candidate = Join-Path $base "envs\chatbot_llm\python.exe"
        if (Test-Path $candidate) { return @($candidate) }
    }
    if (Get-Command py -ErrorAction SilentlyContinue) { return @("py", "-3") }
    if (Get-Command python -ErrorAction SilentlyContinue) { return @("python") }
    throw "No Python found: set CARLEGID_PYTHON to the python.exe of CarlEgid's environment."
}

$python = @(Find-CarlEgidPython)
$arguments = @()
if ($python.Count -gt 1) { $arguments += $python[1..($python.Count - 1)] }
$arguments += @("-m", "engine.launch", $Command)
if ($NoBrowser) { $arguments += "--no-browser" }

Push-Location $Project
try {
    & $python[0] @arguments
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
