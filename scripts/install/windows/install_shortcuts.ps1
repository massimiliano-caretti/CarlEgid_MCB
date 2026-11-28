# =====================================================================
#  Installs CarlEgid as a Windows application (current user only, no administrator rights):
#   - "CarlEgid" in the Start menu (opens CarlEgid in an app window)
#   - optional: start of the engine at login, without windows (-AtLogin)
#  Usage:  powershell -ExecutionPolicy Bypass -File scripts\install\windows\install_shortcuts.ps1 [-AtLogin] [-Remove]
#  Only the two shortcut files CarlEgid creates are written or removed, nothing else.
# =====================================================================
param([switch]$AtLogin, [switch]$Remove)
$ErrorActionPreference = "Stop"
$Project = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path   # scripts\install\windows -> the repository root
$Script = Join-Path $Project "scripts\launch\windows\carlegid.ps1"
$Programs = [Environment]::GetFolderPath("Programs")
$Startup = [Environment]::GetFolderPath("Startup")
$MenuLink = Join-Path $Programs "CarlEgid.lnk"
$LoginLink = Join-Path $Startup "CarlEgid engine.lnk"

if ($Remove) {
    foreach ($link in @($MenuLink, $LoginLink)) { if (Test-Path $link) { Remove-Item -LiteralPath $link } }
    Write-Output "CarlEgid shortcuts removed."
    exit 0
}

function New-CarlEgidShortcut([string]$Path, [string]$Command, [string]$Description) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($Path)
    $link.TargetPath = "powershell.exe"
    $link.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Script`" $Command"
    $link.WorkingDirectory = $Project
    $link.Description = $Description
    $link.WindowStyle = 7                                   # minimised: no console window in the way
    $link.Save()
}

New-CarlEgidShortcut $MenuLink "open" "CarlEgid - local AI assistant"
Write-Output "Start menu: $MenuLink"
if ($AtLogin) {
    New-CarlEgidShortcut $LoginLink "start -NoBrowser" "CarlEgid engine at login"
    Write-Output "At login: $LoginLink"
}
