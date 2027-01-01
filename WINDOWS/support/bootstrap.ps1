# =====================================================================
#  Install CarlEgid (Windows): double-click "WINDOWS\Install CarlEgid.cmd", or
#      powershell -ExecutionPolicy Bypass -File WINDOWS\support\bootstrap.ps1 [--yes] [--dry-run]
#  It finds conda (or installs Miniforge into %USERPROFILE%\miniforge3, for you only, no administrator rights), then
#  hands over to scripts\install\setup_carlegid.py, the same installer on every system. Run it again to repair.
#  Windows PowerShell 5.1 or later.
# =====================================================================
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Setup = Join-Path $Root "scripts\install\setup_carlegid.py"
$Yes = $args -contains "--yes" -or $args -contains "-y"
$Dry = $args -contains "--dry-run"
$Forward = @($args)

function Find-Conda {
    if ($env:CONDA_EXE -and (Test-Path $env:CONDA_EXE)) { return $env:CONDA_EXE }
    foreach ($name in @("conda", "mamba")) {
        $found = Get-Command $name -ErrorAction SilentlyContinue
        if ($found -and $found.Source -like "*.exe") { return $found.Source }
    }
    foreach ($base in @("$env:USERPROFILE\miniforge3", "$env:USERPROFILE\mambaforge", "$env:USERPROFILE\miniconda3",
                        "$env:USERPROFILE\anaconda3", "$env:LOCALAPPDATA\miniforge3", "$env:ProgramData\miniforge3")) {
        $candidate = Join-Path $base "Scripts\conda.exe"
        if (Test-Path $candidate) { return $candidate }
    }
    return $null
}

$Conda = Find-Conda
if (-not $Conda) {
    $Url = "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Windows-x86_64.exe"
    $Target = Join-Path $env:USERPROFILE "miniforge3"
    Write-Output "CarlEgid will install, for you only and without administrator rights:"
    Write-Output "  - Miniforge (Python and its package manager, about 0.1 GB, free and open source) into $Target;"
    Write-Output "  - then its own Python environments, Ollama when missing, an AI model that fits this computer, and"
    Write-Output "    its Start menu entry; the full list with every size is shown next. Your files are never touched."
    if ($Dry) {
        Write-Output "(dry run: Miniforge would be downloaded from $Url)"
        exit 0
    }
    if (-not $Yes) {
        $answer = Read-Host "Install CarlEgid? [Y/n]"
        if ($answer -and $answer -notmatch "^(y|yes|s|si)$") { Write-Output "Nothing was changed."; exit 1 }
        $Forward += "--yes"                     # one question only: the plan below goes ahead
    }
    $Installer = Join-Path $env:TEMP "Miniforge3-Windows-x86_64.exe"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $Url -OutFile $Installer -UseBasicParsing
    # the SHA-256 GitHub lists for that release file (the API's "digest" of the asset)
    $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/conda-forge/miniforge/releases/latest" -UseBasicParsing
    $Digest = ($Release.assets | Where-Object { $_.name -eq "Miniforge3-Windows-x86_64.exe" } | Select-Object -First 1).digest
    $Expected = if ($Digest) { ([string]$Digest) -replace "^sha256:", "" } else { "" }
    $Actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $Installer).Hash
    if (-not $Expected -or $Expected.ToLower() -ne $Actual.ToLower()) {     # the checksum Miniforge publishes
        Remove-Item -LiteralPath $Installer -ErrorAction SilentlyContinue
        throw "The Miniforge download does not match its published SHA-256: nothing was installed."
    }
    $process = Start-Process -FilePath $Installer -Wait -PassThru -ArgumentList @(
        "/S", "/InstallationType=JustMe", "/AddToPath=0", "/RegisterPython=0", "/D=$Target")
    Remove-Item -LiteralPath $Installer -ErrorAction SilentlyContinue
    if ($process.ExitCode -ne 0) { throw "The Miniforge installer failed (code $($process.ExitCode))" }
    $Conda = Join-Path $Target "Scripts\conda.exe"
}

$Base = Split-Path (Split-Path $Conda -Parent) -Parent       # ...\Scripts\conda.exe -> the Miniforge folder
$Python = Join-Path $Base "python.exe"
& $Python $Setup --conda $Conda @Forward
exit $LASTEXITCODE
