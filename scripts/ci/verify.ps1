# =====================================================================
#  Local verification pipeline of CarlEgid (Windows; no hosted CI): stage 1 fast offline gate, stage 2 full suite in
#  shards compared with the last recorded run, stage 3 benchmarks only when asked. The logic is scripts/ci/verify.py;
#  each run writes data\ci\<commit>-<env-hash>.json.
#
#  Usage: powershell -ExecutionPolicy Bypass -File scripts\ci\verify.ps1 [--stage all|fast|suite|bench]
#             [--shards N] [--jobs N] [--only PATTERN] [--baseline FILE] [--fresh] [-- <release_gate arguments>]
#  The engine's Python: $env:CARLEGID_PYTHON, else %USERPROFILE%\miniforge3\envs\chatbot_llm\python.exe, else the
#  python of the PATH. Nothing is installed or downloaded; no model is called (except stage 3).
# =====================================================================
$ErrorActionPreference = "Stop"
$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Python = $env:CARLEGID_PYTHON
if (-not $Python) { $Python = Join-Path $env:USERPROFILE "miniforge3\envs\chatbot_llm\python.exe" }
if (-not (Test-Path $Python)) {
    $Found = Get-Command python -ErrorAction SilentlyContinue
    if ($Found) { $Python = $Found.Source } else { Write-Error "Python not found: set CARLEGID_PYTHON"; exit 2 }
}
Push-Location $ProjectDir
try {
    & $Python (Join-Path $ProjectDir "scripts\ci\verify.py") @args
    $Code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $Code
