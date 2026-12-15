"""
The languages of a CodiCEBook's machine kernel besides Python (CodiCEBook phase 3, interface.notebook_julia_r, off
by default): Julia through IJulia, R through IRkernel. Each runs through the SAME helper and host as Python
(engine/sandbox/helpers/notebook_kernel.py, engine/tools/code/notebook_kernel.py): the same Jupyter protocol, the same
sandbox plan (its folder the only writable one, the network off unless the owner opened it, no secret variables, the
memory and time limits), the same Stop (SIGINT: the kernel interrupts the running cell and keeps its variables), the
same idle closing and the same budget.

The launch command is built HERE from the settings, never read from the user's kernelspecs (a kernelspec is a command
line anyone may have written): the language's own program and the dedicated folder its kernel package lives in.

    interface.notebook_julia           ~/.juliaup/bin/julia   juliaup's launcher is resolved to the real binary of its
                                                              default channel (juliaup.json), never run itself
    interface.notebook_julia_project   ~/.local/share/carlegid/julia-kernel   the Julia project holding IJulia
    interface.notebook_r               /usr/bin/R
    interface.notebook_r_library       ~/.local/share/carlegid/r-library      the R library holding IRkernel

Julia's depot (~/.julia: the packages and their precompiled caches) is read-only inside the sandbox, as every
toolchain of HOME; a writable depot in the helper's private temporary folder ("{private}") comes first, so whatever
Julia wants to write goes there and is gone with the kernel. Pkg is offline.

Nothing here starts a process: what is missing is found by looking at files, and said by name (kernel_for raises
KernelMissing with the message the page shows), never a crash.

    kernel_for(language, interface)    a LanguageKernel, or KernelMissing naming what to install
    available(interface)               {julia: "" | what is missing, r: ...} (the switch off: not looked at)
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.i18n import msg

LANGUAGES = ("julia", "r")
DEFAULTS = {"notebook_julia": "~/.juliaup/bin/julia", "notebook_julia_project": "~/.local/share/carlegid/julia-kernel",
            "notebook_r": "/usr/bin/R", "notebook_r_library": "~/.local/share/carlegid/r-library"}
JULIA_START = "import IJulia; IJulia.run_kernel()"
R_START = "IRkernel::main()"
MAX_PACKAGES = 2000
VERSION_FIELD = re.compile(r"^Version:\s*(\S+)", re.MULTILINE)


class KernelMissing(Exception):
    """What the language's kernel lacks on this computer, said by name (the message the page shows)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class LanguageKernel:
    """How to start one language's kernel: the helper receives spec() and runs argv under the sandbox plan."""
    language: str                       # julia | r
    name: str                           # the kernelspec name a notebook of this language carries
    display: str                        # Julia | R
    argv: tuple[str, ...]               # with {connection_file}, as a kernelspec's argv
    env: dict[str, str]                 # "{private}" = the helper's private temporary folder
    readable: tuple[Path, ...]          # bound read-only in the sandbox (the program, the kernel package's folder)
    version: str                        # the language's version, read from its installation
    package: str                        # the kernel package and its version: "IJulia 1.34.5", "IRkernel 1.3.2"
    packages: dict[str, str] = field(default_factory=dict)     # what the kernel's library holds, for the run record

    def spec(self) -> dict[str, Any]:
        return {"name": self.name, "language": self.language, "display_name": self.display, "argv": list(self.argv),
                "env": dict(self.env), "interrupt_mode": "signal", "package": self.package,
                "version": self.version}


def _setting(interface: Any, name: str) -> Path:
    value = getattr(interface, name, None) or DEFAULTS[name]
    return Path(os.path.expanduser(str(value)))


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# Julia
# --------------------------------------------------------------------------- #

def julia_binary(path: Path) -> Path | None:
    """The real julia of `path`: juliaup's launcher is resolved through juliaup.json (its default channel)."""
    if not path.exists():
        return None
    real = path.resolve()
    if not real.name.startswith("julialauncher") and real.name != "juliaup":
        return real
    depot = Path(os.path.expanduser(os.environ.get("JULIAUP_DEPOT_PATH") or "~/.julia"))
    config = depot / "juliaup" / "juliaup.json"
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
        channel = str(data.get("Default") or "release")
        version = data["InstalledChannels"][channel]["Version"]
        binary = (config.parent / data["InstalledVersions"][version]["BinaryPath"]).resolve()
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return binary if binary.is_file() else None


def julia_version(binary: Path) -> str:
    found = re.search(r'JULIA_VERSION_STRING\s+"([^"]+)"',
                      _read(binary.parent.parent / "include" / "julia" / "julia_version.h"))
    if found:
        return found.group(1)
    named = re.search(r"julia-(\d+\.\d+\.\d+[\w.-]*?)(?:\+|$)", binary.parent.parent.name)
    return named.group(1) if named else ""


def manifest_packages(project: Path) -> dict[str, str]:
    """{name: version} of a Julia project's Manifest.toml (the standard libraries carry no version)."""
    packages: dict[str, str] = {}
    name = ""
    for line in _read(project / "Manifest.toml").splitlines():
        header = re.match(r"^\[\[deps\.([^\]]+)\]\]", line.strip())
        if header:
            name = header.group(1)
            continue
        version = re.match(r'^version\s*=\s*"([^"]+)"', line.strip())
        if name and version and len(packages) < MAX_PACKAGES:
            packages[name] = version.group(1)
    return dict(sorted(packages.items()))


def julia_depot() -> Path:
    first = (os.environ.get("JULIA_DEPOT_PATH") or "").split(os.pathsep)[0]
    return Path(os.path.expanduser(first or "~/.julia"))


def julia_kernel(interface: Any) -> LanguageKernel:
    configured = _setting(interface, "notebook_julia")
    binary = julia_binary(configured)
    if binary is None:
        raise KernelMissing(msg("Julia is not installed at {path} (Settings: interface.notebook_julia): install Julia, "
                                "e.g. with juliaup", path=str(configured)))
    project = _setting(interface, "notebook_julia_project")
    if 'IJulia = "' not in _read(project / "Project.toml"):
        raise KernelMissing(msg("IJulia is not installed in {path} (Settings: interface.notebook_julia_project): "
                                "install it there with julia --project={path} -e 'using Pkg; Pkg.add(\"IJulia\")'",
                                path=str(project)))
    packages = manifest_packages(project)
    depot = julia_depot()
    if "IJulia" not in packages or not (depot / "packages" / "IJulia").is_dir():
        raise KernelMissing(msg("IJulia is declared in {path} but not installed: run julia --project={path} "
                                "-e 'using Pkg; Pkg.instantiate()'", path=str(project)))
    version = julia_version(binary)
    argv = (str(binary), "-i", "--color=yes", f"--project={project}", "--startup-file=no", "--history-file=no",
            "-e", JULIA_START, "{connection_file}")
    env = {"JULIA_DEPOT_PATH": os.pathsep.join(["{private}/julia-depot", str(depot), ""]),
           "JULIA_PKG_OFFLINE": "true"}
    return LanguageKernel("julia", f"julia-{'.'.join(version.split('.')[:2])}" if version else "julia", "Julia", argv,
                          env, (binary.parent.parent, project, depot), version, f"IJulia {packages['IJulia']}",
                          packages)


# --------------------------------------------------------------------------- #
# R
# --------------------------------------------------------------------------- #

def r_home(binary: Path) -> Path | None:
    """R_HOME: the R_HOME_DIR its start script names, else the folder above bin/."""
    found = re.search(r"^R_HOME_DIR=(\S+)", _read(binary)[:20000], re.MULTILINE)
    home = Path(found.group(1)) if found else binary.resolve().parent.parent / "lib" / "R"
    return home if (home / "library" / "base").is_dir() else None


def description_version(folder: Path) -> str:
    found = VERSION_FIELD.search(_read(folder / "DESCRIPTION"))
    return found.group(1) if found else ""


def library_packages(library: Path) -> dict[str, str]:
    try:
        names = sorted(os.listdir(library))[:MAX_PACKAGES]
    except OSError:
        return {}
    return {name: version for name in names if (version := description_version(library / name))}


def r_kernel(interface: Any) -> LanguageKernel:
    binary = _setting(interface, "notebook_r")
    home = r_home(binary) if binary.is_file() else None
    if home is None:
        raise KernelMissing(msg("R is not installed at {path} (Settings: interface.notebook_r): install R, e.g. the "
                                "r-base package", path=str(binary)))
    library = _setting(interface, "notebook_r_library")
    package = description_version(library / "IRkernel")
    if not package:
        raise KernelMissing(msg("IRkernel is not installed in {path} (Settings: interface.notebook_r_library): install "
                                "it there with R -e 'install.packages(\"IRkernel\", lib=\"{path}\")'",
                                path=str(library)))
    argv = (str(binary), "--no-echo", "--no-restore", "--no-save", "--no-init-file", "-e", R_START, "--args",
            "{connection_file}")
    env = {"R_LIBS_USER": str(library), "R_LIBS": str(library)}
    home_folder = Path.home().resolve()
    inside = tuple(path for path in (binary.resolve().parent, home) if home_folder in path.resolve().parents)
    return LanguageKernel("r", "ir", "R", argv, env, (library, *inside), description_version(home / "library" / "base"),
                          f"IRkernel {package}", library_packages(library))


# --------------------------------------------------------------------------- #
# The entry points
# --------------------------------------------------------------------------- #

def kernel_for(language: str, interface: Any) -> LanguageKernel:
    """The kernel of `language` (julia, r) as installed now; KernelMissing names what is missing."""
    if language == "julia":
        return julia_kernel(interface)
    if language == "r":
        return r_kernel(interface)
    raise KernelMissing(msg("CodiCEBook runs Python, Julia and R cells: {language} is not one of them",
                            language=str(language)[:40]))


def available(interface: Any) -> dict[str, str]:
    """{language: "" when its kernel can start, else what is missing} (only looked at with the switch on)."""
    found = {}
    for language in LANGUAGES:
        try:
            kernel_for(language, interface)
            found[language] = ""
        except KernelMissing as missing:
            found[language] = missing.message
    return found

