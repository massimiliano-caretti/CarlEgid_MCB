"""
The Julia installation of this computer: where `julia` is, which version it is, and which packages its environments
hold. Only files and one cached `julia --version` call: no package is loaded, nothing is installed.

  find_julia(settings)        julia.executable (setting) > PATH / extra program folders > juliaup's folders
                              (~/.juliaup/bin on Linux / macOS, %LOCALAPPDATA%\\Microsoft\\WindowsApps on Windows)
  julia_version(executable)   (1, 12, 6) from `julia --version` (cached per executable)
  depot()                     the first entry of JULIA_DEPOT_PATH, else ~/.julia
  default_environment(ver)    <depot>/environments/v<major>.<minor> (the "@v#.#" environment of the load path)
  environment_packages(dir)   package names of an environment's Project.toml ([deps] + [extras])
  available_packages(...)     what `using X` can load: the project's environment + the default one + the stdlib
  install_hint(os)            how the user installs Julia (juliaup, the official installer) per operating system
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

VERSION_TIMEOUT_S = 20
CACHE_TTL_S = 600.0
# Packages of the standard library: always loadable, never "missing"
STDLIB = frozenset({
    "Base64", "CRC32c", "Dates", "DelimitedFiles", "Distributed", "Downloads", "FileWatching", "InteractiveUtils",
    "LazyArtifacts", "LibGit2", "Libdl", "LinearAlgebra", "Logging", "Markdown", "Mmap", "Pkg", "Printf", "Profile",
    "REPL", "Random", "SHA", "Serialization", "SharedArrays", "Sockets", "SparseArrays", "Statistics", "SuiteSparse",
    "TOML", "Tar", "Test", "UUIDs", "Unicode", "ArgTools", "NetworkOptions", "StyledStrings", "JuliaSyntaxHighlighting",
})
INSTALL_HINTS = {
    "linux": "curl -fsSL https://install.julialang.org | sh",
    "macos": "curl -fsSL https://install.julialang.org | sh  (or: brew install juliaup)",
    "windows": "winget install --name Julia --id 9NJNWW8PVKMN -e -s msstore",
}

_lock = threading.Lock()
_versions: dict[str, tuple[float, tuple[int, ...] | None]] = {}


def _julia_settings(settings: Any) -> Any:
    return getattr(settings, "julia", None)


def juliaup_folders() -> list[Path]:
    """Where juliaup puts its `julia` launcher (searched after the PATH)."""
    folders = [Path.home() / ".juliaup" / "bin"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        folders.append(Path(local) / "Microsoft" / "WindowsApps")
        folders.append(Path(local) / "Programs" / "Julia" / "bin")
    folders += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    return folders


def find_julia(settings: Any = None) -> str:
    """Absolute path of the julia executable ("" when Julia is not installed)."""
    configured = str(getattr(_julia_settings(settings), "executable", "") or "").strip()
    if configured:
        from engine.core.platform.program_paths import find_configured
        return find_configured(configured) or ""
    from engine.core.platform.program_paths import which
    found = which("julia")
    if found:
        return found
    for folder in juliaup_folders():
        for name in ("julia", "julia.exe"):
            candidate = folder / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return ""


def parse_version(text: str) -> tuple[int, ...] | None:
    match = re.search(r"julia version (\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(part) for part in match.groups()) if match else None


def julia_version(executable: str) -> tuple[int, ...] | None:
    """The version of a julia executable (cached; None when it cannot be run)."""
    if not executable:
        return None
    now = time.monotonic()
    with _lock:
        hit = _versions.get(executable)
        if hit and now - hit[0] < CACHE_TTL_S:
            return hit[1]
    try:
        run = subprocess.run([executable, "--startup-file=no", "--version"], capture_output=True, text=True,
                             timeout=VERSION_TIMEOUT_S, check=False)
        version = parse_version(run.stdout + run.stderr)
    except (OSError, subprocess.TimeoutExpired):
        version = None
    with _lock:
        _versions[executable] = (now, version)
    return version


def version_text(version: tuple[int, ...] | None) -> str:
    return ".".join(str(part) for part in version) if version else "unknown version"


def depot() -> Path:
    """The user's Julia depot (packages, compiled caches, environments)."""
    entries = [e for e in os.environ.get("JULIA_DEPOT_PATH", "").split(os.pathsep) if e.strip()]
    return Path(os.path.expanduser(entries[0])) if entries else Path.home() / ".julia"


def default_environment(version: tuple[int, ...] | None) -> Path | None:
    """The "@v#.#" environment of this Julia version (None when the version is unknown)."""
    if not version or len(version) < 2:
        return None
    return depot() / "environments" / f"v{version[0]}.{version[1]}"


def read_toml(path: Path) -> dict[str, Any]:
    """A TOML file as a dict ({} when it is missing or invalid: a broken file never breaks a turn)."""
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {}


def project_file(folder: Path) -> Path | None:
    """The project file of an environment folder (JuliaProject.toml wins, as in Julia)."""
    for name in ("JuliaProject.toml", "Project.toml"):
        candidate = Path(folder) / name
        if candidate.is_file():
            return candidate
    return None


def environment_packages(folder: Path | None) -> set[str]:
    """Package names an environment lists ([deps] and [extras], e.g. the test-only ones)."""
    if folder is None:
        return set()
    path = project_file(folder)
    if path is None:
        return set()
    data = read_toml(path)
    names = set()
    for section in ("deps", "extras", "weakdeps"):
        value = data.get(section)
        if isinstance(value, dict):
            names |= {str(name) for name in value}
    if data.get("name"):
        names.add(str(data["name"]))                  # the package itself is loadable in its own project
    return names


def available_packages(settings: Any = None, project_root: Path | None = None) -> set[str]:
    """What `using X` can load in a session started with --project=<project_root>: that environment, the default
    environment of this Julia version and the standard library (the load path "@", "@v#.#", "@stdlib")."""
    version = julia_version(find_julia(settings))
    names = set(STDLIB)
    names |= environment_packages(default_environment(version))
    if project_root is not None:
        names |= environment_packages(Path(project_root))
    return names


def installed_in_depot(name: str) -> bool:
    """The package was downloaded into the depot at least once (it may still not be in a loadable environment)."""
    return (depot() / "packages" / name).is_dir()


def current_os() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def install_hint(os_name: str | None = None) -> str:
    return INSTALL_HINTS.get(os_name or current_os(), INSTALL_HINTS["linux"])


def package_hint(name: str) -> str:
    """How the user adds a package to the default environment: the same command in bash, zsh, cmd.exe and PowerShell
    (no quote inside the Julia code: PowerShell ends a "..." string at an escaped \\" and broke the command)."""
    return f'julia -e "using Pkg; Pkg.add(String(:{name}))"  (or in the Julia REPL: ] add {name})'


def missing_julia_message(os_name: str | None = None) -> str:
    return ("Julia is not installed on this computer: ask the user to install it (juliaup, the official installer, "
            f"free, MIT licence): `{install_hint(os_name)}`. Do not install it yourself: CarlEgid installs nothing "
            "without the user's explicit OK.")


def clear_cache() -> None:
    with _lock:
        _versions.clear()
