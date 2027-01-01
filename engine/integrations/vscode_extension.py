"""
CarlEgid's own VS Code extension (integrations/vscode-carlegid), installed, removed and checked from the engine:
Settings > Integrations > "CarlEgid in VS Code" (owner only, /api/integrations/vscode) and
scripts/install/install_vscode_extension.sh, which calls this module.

  find_cli()          the `code` command: PATH (code, code-insiders, codium), then the usual install places of
                      Linux, macOS and Windows; None = VS Code is not installed (the interface proposes installing it)
  status(settings)    {vscode, cli, vscode_version, installed, installed_version, available_version, install_hint, ...}
  install(settings)   packs the extension into a .vsix with THIS engine's ports inside (lib/engine_ports.json, read by
                      lib/engine_detect.js; with the path of its local owner key, lib/local_proof.js), then `code --install-extension <vsix> --force`; without `code` (older
                      VS Code) the folder is copied into ~/.vscode/extensions instead
  uninstall()         `code --uninstall-extension carlegid.carlegid-vscode` and the copied folders removed

The ports matter: the extension's "auto" address would otherwise try 8780, the default port of another engine that
may run on the same computer. VS Code picks a CLI install up in its open windows (a reload may still be needed).
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

PROJECT = Path(__file__).resolve().parents[2]
SOURCE = PROJECT / "integrations" / "vscode-carlegid"
EXTENSION_ID = "carlegid.carlegid-vscode"
DOWNLOAD_URL = "https://code.visualstudio.com/download"
FOLDERS = ("src", "lib", "media", "l10n")
TIMEOUT_S = 180


def _known_places() -> list[Path]:
    """Where VS Code's command usually is when it is not on PATH."""
    home = Path.home()
    system = platform.system()
    if system == "Darwin":
        return [Path("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"),
                home / "Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"]
    if system == "Windows":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        return [local / "Programs" / "Microsoft VS Code" / "bin" / "code.cmd",
                program_files / "Microsoft VS Code" / "bin" / "code.cmd"]
    return [Path("/usr/bin/code"), Path("/snap/bin/code"), Path("/usr/share/code/bin/code"),
            Path("/var/lib/flatpak/exports/bin/com.visualstudio.code")]


def find_cli() -> str | None:
    """VS Code's command line (`code`), or None when VS Code is not installed."""
    override = os.environ.get("CARLEGID_VSCODE_CLI")
    if override is not None:
        return shutil.which(override) if override else None
    for name in ("code", "code-insiders", "codium"):
        found = shutil.which(name)
        if found:
            return found
    return next((str(place) for place in _known_places() if place.is_file()), None)


def install_hint() -> str:
    """How to install VS Code on this system (a command when there is a usual one)."""
    system = platform.system()
    if system == "Darwin":
        return "brew install --cask visual-studio-code"
    if system == "Windows":
        return "winget install -e --id Microsoft.VisualStudioCode"
    if shutil.which("snap"):
        return "sudo snap install code --classic"
    return ""


def _run(cli: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([cli, *args], capture_output=True, text=True, timeout=TIMEOUT_S, check=False)


def available_version() -> str:
    """The version of the extension this engine carries."""
    return str(json.loads((SOURCE / "package.json").read_text(encoding="utf-8"))["version"])


def _extensions_dir() -> Path:
    return Path.home() / ".vscode" / "extensions"


def installed_version(cli: str | None) -> str | None:
    """The installed version (`code --list-extensions --show-versions`, else a copied folder), None = not installed."""
    if cli:
        try:
            listing = _run(cli, "--list-extensions", "--show-versions").stdout
        except (OSError, subprocess.TimeoutExpired):
            listing = ""
        for line in listing.splitlines():
            name, _, version = line.strip().partition("@")
            if name.lower() == EXTENSION_ID:
                return version or "?"
        return None
    copies = sorted(_extensions_dir().glob(f"{EXTENSION_ID}-*"))
    return copies[-1].name.rsplit("-", 1)[-1] if copies else None


def _vscode_version(cli: str | None) -> str:
    if not cli:
        return ""
    try:
        lines = _run(cli, "--version").stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return lines[0].strip() if lines else ""


def ports(settings: Any) -> dict[str, int]:
    """This engine's ports, written into the package so the extension's "auto" address finds THIS engine."""
    server = settings.server
    return {"engine": int(server.engine_port), "interface": int(server.interface_port)}


def packaged(settings: Any) -> dict[str, Any]:
    """lib/engine_ports.json: this engine's ports and where its local owner key is (SEC-16b, lib/local_proof.js reads
    it; the path only, never the key). No data folder: the ports only, the extension then looks for the key itself."""
    from engine.security.auth.local_proof import key_path

    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    return {**ports(settings), **({"local_key_file": str(key_path(data_dir))} if data_dir is not None else {})}


def status(settings: Any) -> dict[str, Any]:
    cli = find_cli()
    installed = installed_version(cli)
    return {"vscode": bool(cli), "cli": cli or "", "vscode_version": _vscode_version(cli),
            "installed": installed is not None, "installed_version": installed or "",
            "available_version": available_version(), "extension_id": EXTENSION_ID,
            "install_hint": install_hint(), "download_url": DOWNLOAD_URL, "ports": ports(settings)}


def _files() -> list[Path]:
    files = [SOURCE / "package.json", SOURCE / "extension.js", SOURCE / "README.md", *sorted(SOURCE.glob("package.nls*.json"))]
    for folder in FOLDERS:
        files += sorted(path for path in (SOURCE / folder).rglob("*") if path.is_file())
    return files


def pack(target: Path, engine_ports: dict[str, Any]) -> Path:
    """The .vsix (a zip: the manifest VS Code reads, the content types, the extension's files under extension/)."""
    package = json.loads((SOURCE / "package.json").read_text(encoding="utf-8"))
    identity = {key: escape(str(package[key]), {'"': "&quot;"}) for key in ("name", "version", "publisher")}
    manifest = f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Language="en-US" Id="{identity['name']}" Version="{identity['version']}" Publisher="{identity['publisher']}"/>
    <DisplayName>{escape(package.get('displayName', package['name']))}</DisplayName>
    <Description xml:space="preserve">CarlEgid</Description>
    <Properties><Property Id="Microsoft.VisualStudio.Code.Engine" Value="{escape(package['engines']['vscode'])}"/></Properties>
  </Metadata>
  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
  <Dependencies/>
  <Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/></Assets>
</PackageManifest>
"""
    files = _files()
    types = {path.suffix for path in files} | {".vsixmanifest", ".json"}
    content_types = ('<?xml version="1.0" encoding="utf-8"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     + "".join(f'<Default Extension="{suffix}" ContentType="application/octet-stream"/>'
                               for suffix in sorted(types) if suffix) + "</Types>")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("extension.vsixmanifest", manifest)
        archive.writestr("[Content_Types].xml", content_types)
        for path in files:
            archive.write(path, "extension/" + path.relative_to(SOURCE).as_posix())
        archive.writestr("extension/lib/engine_ports.json", json.dumps(engine_ports))
    return target


def _forget_obsolete() -> None:
    """A folder VS Code once marked obsolete stays ignored even when copied back: drop CarlEgid's marks."""
    marks_file = _extensions_dir() / ".obsolete"
    if not marks_file.is_file():
        return
    marks = json.loads(marks_file.read_text(encoding="utf-8") or "{}")
    kept = {name: value for name, value in marks.items() if not name.startswith(f"{EXTENSION_ID}-")}
    if kept != marks:
        marks_file.write_text(json.dumps(kept), encoding="utf-8")


def _remove_copies() -> None:
    for folder in _extensions_dir().glob(f"{EXTENSION_ID}-*"):
        shutil.rmtree(folder, ignore_errors=True)


class InstallError(RuntimeError):
    """VS Code refused the install or the removal (its own message)."""


def install(settings: Any) -> dict[str, Any]:
    """Installs (or updates) the extension with this engine's ports; returns the new status."""
    cli = find_cli()
    engine_ports = packaged(settings)
    if cli:
        try:                                                  # a clean slate, as the script always did
            _run(cli, "--uninstall-extension", EXTENSION_ID)
        except (OSError, subprocess.TimeoutExpired):
            pass
        _remove_copies()
        _forget_obsolete()
        with tempfile.TemporaryDirectory(prefix="carlegid-vsix-") as work:
            vsix = pack(Path(work) / f"carlegid-vscode-{available_version()}.vsix", engine_ports)
            done = _run(cli, "--install-extension", str(vsix), "--force")
        if done.returncode != 0:
            raise InstallError((done.stderr or done.stdout).strip() or f"exit code {done.returncode}")
    else:                                                     # older VS Code without its command: copy the folder
        _run_copy(engine_ports)
    return status(settings)


def _run_copy(engine_ports: dict[str, Any]) -> None:
    _remove_copies()
    _forget_obsolete()
    target = _extensions_dir() / f"{EXTENSION_ID}-{available_version()}"
    for path in _files():
        destination = target / path.relative_to(SOURCE)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    (target / "lib" / "engine_ports.json").write_text(json.dumps(engine_ports), encoding="utf-8")


def uninstall(settings: Any) -> dict[str, Any]:
    """Removes the extension (VS Code's command, and any copied folder); returns the new status."""
    cli = find_cli()
    if cli and installed_version(cli) is not None:
        done = _run(cli, "--uninstall-extension", EXTENSION_ID)
        if done.returncode != 0:
            raise InstallError((done.stderr or done.stdout).strip() or f"exit code {done.returncode}")
    _remove_copies()
    return status(settings)


def main(argv: list[str]) -> int:
    """scripts/install/install_vscode_extension.sh [--remove]: the same install, from the command line."""
    from engine.core.settings import get_settings
    settings = get_settings()
    try:
        result = uninstall(settings) if "--remove" in argv else install(settings)
    except InstallError as error:
        print(f"VS Code refused: {error}", file=sys.stderr)
        return 1
    if "--remove" in argv:
        print("CarlEgid extension removed.")
        return 0
    where = f"with {result['cli']}" if result["cli"] else "by copying it into ~/.vscode/extensions"
    print(f"CarlEgid extension {result['available_version']} installed {where} (engine port {result['ports']['engine']}).")
    print("In VS Code: Ctrl+Shift+P -> 'Developer: Reload Window' if a window was open.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
