# =====================================================================
#  Declarative install of CarlEgid's Python environments (Windows), the same steps as scripts/install/install_engine.sh:
#    1. the conda environments from requirements\*.conda.yml (engine "chatbot_llm", agent "chatbot_agent"),
#       created when missing, left as they are when present;
#    2. the exact versions of requirements\<set>.lock.txt installed into each (-Hashes: the hash-locked copies
#       <set>.hashes.txt with --require-hashes, when they exist); -Dev adds requirements\dev.lock.txt to the engine;
#    3. the optional system programs: found / missing (CarlEgid never installs them).
#  -ProfileName minimal | coding installs only that profile's packages into the engine environment (I217 M6): the lock
#  group requirements\engine-<profile>.lock.txt; full (the default) is engine.lock.txt. The profile itself is chosen
#  in config\settings.local.yaml (features: profile: <name>).
#  No model, voice or browser is downloaded; no version is changed.
#
#  Usage: powershell -ExecutionPolicy Bypass -File scripts\install\install_engine.ps1 [-DryRun] [-Dev] [-Hashes] [-EngineOnly] [-ProfileName full|minimal|coding]
#  Conda: $env:CONDA_EXE, else conda / mamba on the PATH, else %USERPROFILE%\miniforge3\Scripts\conda.exe.
# =====================================================================
param([switch]$DryRun, [switch]$Dev, [switch]$Hashes, [switch]$EngineOnly,
      [ValidateSet("full", "minimal", "coding")][string]$ProfileName = "full")
$ErrorActionPreference = "Stop"
$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Req = Join-Path $ProjectDir "requirements"
$Sets = if ($EngineOnly) { @("engine") } else { @("engine", "agent") }

function Invoke-Step([string]$Exe, [string[]]$Arguments) {
    Write-Host ("+ " + $Exe + " " + ($Arguments -join " "))
    if (-not $DryRun) {
        & $Exe @Arguments
        if ($LASTEXITCODE -ne 0) { throw "failed ($LASTEXITCODE): $Exe" }
    }
}

$Conda = $env:CONDA_EXE
if (-not $Conda) {
    foreach ($name in @("conda", "mamba")) {
        $found = Get-Command $name -ErrorAction SilentlyContinue
        if ($found) { $Conda = $found.Source; break }
    }
}
if (-not $Conda) {
    $candidate = Join-Path $env:USERPROFILE "miniforge3\Scripts\conda.exe"
    if (Test-Path $candidate) { $Conda = $candidate }
}
if (-not $Conda) {
    if ($DryRun) { $Conda = "conda"; Write-Host "(conda not found: the plan below uses 'conda')" }
    else { Write-Error "conda / mamba not found: install Miniforge (https://github.com/conda-forge/miniforge), then run this again."; exit 2 }
}

$Base = try { (& $Conda info --base 2>$null) } catch { $null }
if (-not $Base) { $Base = Join-Path $env:USERPROFILE "miniforge3" }
$Present = try { (& $Conda env list 2>$null) | ForEach-Object { ($_ -split "\s+")[0] } } catch { @() }

foreach ($set in $Sets) {
    $yml = Join-Path $Req "$set.conda.yml"
    $name = ((Get-Content $yml | Where-Object { $_ -match "^name:" } | Select-Object -First 1) -replace "^name:\s*", "").Trim()
    Write-Host "== $set environment: $name ($yml)"
    if ($Present -contains $name) { Write-Host "   already present: left as it is" }
    else { Invoke-Step $Conda @("env", "create", "-f", $yml) }
    $python = Join-Path $Base "envs\$name\python.exe"
    $group = $set
    if ($set -eq "engine" -and $ProfileName -ne "full") {
        $group = "engine-$ProfileName"         # the profile's lock group (I217 M6)
        Write-Host "   profile ${ProfileName}: set it in config\settings.local.yaml (features: profile: $ProfileName)"
    }
    $hashed = Join-Path $Req "$group.hashes.txt"
    if ($Hashes -and (Test-Path $hashed)) {
        Invoke-Step $python @("-m", "pip", "install", "--require-hashes", "--no-deps", "-r", $hashed)
    } else {
        Invoke-Step $python @("-m", "pip", "install", "-r", (Join-Path $Req "$group.lock.txt"))
    }
    if ($set -eq "engine" -and $Dev) {
        Invoke-Step $python @("-m", "pip", "install", "-r", (Join-Path $Req "dev.lock.txt"))
    }
}

Write-Host "== Optional system programs (CarlEgid never installs them; the doctor lists them too: Settings > Health)"
foreach ($program in @("ollama", "rg", "git", "node", "pandoc", "ffmpeg", "fluidsynth", "djvutxt", "dot", "lilypond",
                       "readpst", "blender")) {
    $found = (Get-Command $program -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    foreach ($envName in @("chatbot_llm", "chatbot_agent", "carlegid_tools")) {
        foreach ($folder in @("", "Library\bin", "Scripts")) {
            $candidate = Join-Path (Join-Path $Base "envs\$envName") (Join-Path $folder "$program.exe")
            if (-not $found -and (Test-Path $candidate)) { $found = $candidate }
        }
    }
    if ($found) { Write-Host ("   found    {0,-12} {1}" -f $program, $found) } else { Write-Host "   missing  $program" }
}
Write-Host "Models are not downloaded by this script: choose and pull them yourself (README `"Requirements`")."
