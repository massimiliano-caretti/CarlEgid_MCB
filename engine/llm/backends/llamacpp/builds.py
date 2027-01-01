"""
The llama.cpp builds already on this computer, the backend of each, and the one that suits its accelerator. Never
downloads or builds anything: a missing build is named with its official download location for the owner to fetch.

Where builds are looked for (in this order; llamacpp.binary set = only that one, as before):
  path          llama-server on the PATH
  conventional  ~/llama.cpp/build/bin, ~/llama.cpp (a build from source)
  folder        llamacpp.build_dirs (a release archive unpacked there, up to three levels down)
  package       the package managers' places: Homebrew (/opt/homebrew/bin, /usr/local/bin), winget (its Links and
                Packages folders), /opt/llama.cpp* and the per-user ~/.local/opt/llama.cpp* (a release unpacked by hand)

The backend of a build comes from the libraries beside it (or in ../lib): libggml-cuda / -hip / -vulkan / -sycl /
-metal / -openvino (.so, .dylib, .dll), else from its folder name (the release archives say it:
llama-b<N>-bin-ubuntu-vulkan-x64), else Homebrew on a Mac (Metal), else a CPU build when only libggml-cpu is there;
otherwise unknown (a static build).

The choice (choose_build) never takes the old pick away without a reason: the first build found (the PATH, as
before) stays unless its backend is KNOWN and another present build has a better one for this accelerator.
llamacpp.accelerator names a backend to use instead of auto (cuda, rocm, vulkan, sycl, metal, openvino, cpu).
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass

from engine.llm.backends.llamacpp.accelerators import Accelerator
from engine.llm.backends.llamacpp.host_probe import HostProbe

BACKENDS = ("cuda", "rocm", "vulkan", "sycl", "metal", "openvino", "cpu")
LIBRARY = re.compile(r"ggml-(cuda|hip|vulkan|sycl|metal|openvino)\b", re.IGNORECASE)
NAME_TOKENS = (("cuda", "cuda"), ("rocm", "rocm"), ("hip", "rocm"), ("vulkan", "vulkan"), ("sycl", "sycl"),
               ("openvino", "openvino"), ("metal", "metal"), ("macos-arm64", "metal"))
VERSION = re.compile(r"\bb(\d{3,6})\b")
CONVENTIONAL = ("~/llama.cpp/build/bin/llama-server", "~/llama.cpp/llama-server")
PACKAGE_PLACES = {
    "Darwin": ("/opt/homebrew/bin/llama-server", "/usr/local/bin/llama-server"),
    "Linux": ("/opt/llama.cpp*/llama-server", "/opt/llama.cpp*/*/llama-server", "/opt/llama.cpp*/bin/llama-server",
              "~/.local/opt/llama.cpp*/llama-server", "~/.local/opt/llama.cpp*/*/llama-server",
              "~/.local/opt/llama.cpp*/*/bin/llama-server", "/home/linuxbrew/.linuxbrew/bin/llama-server"),
    "Windows": ("%LOCALAPPDATA%\\Microsoft\\WinGet\\Links\\llama-server.exe",
                "%LOCALAPPDATA%\\Microsoft\\WinGet\\Packages\\ggml.llamacpp*\\llama-server.exe"),
}
FOLDER_DEPTH = ("", "*", "*/*", "*/*/*")          # llama-server directly in a build folder, or up to 3 levels down
MAX_BUILDS = 24
OLD_PICKS = ("configured", "path", "conventional")   # the places find_binary looked at before (process.py)
RELEASES_URL = "https://github.com/ggml-org/llama.cpp/releases"
BUILD_DOCS_URL = "https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md"
# The release asset of each backend (b<N> = the build number), per operating system
ASSETS = {
    "Linux": {"cuda": "llama-b<N>-bin-ubuntu-cuda-<version>-x64.tar.gz (with cudart-llama-b<N>-bin-ubuntu-cuda-*)",
              "rocm": "llama-b<N>-bin-ubuntu-rocm-<version>-x64.tar.gz",
              "vulkan": "llama-b<N>-bin-ubuntu-vulkan-x64.tar.gz",
              "sycl": "llama-b<N>-bin-ubuntu-sycl-fp16-x64.tar.gz",
              "openvino": "llama-b<N>-bin-ubuntu-openvino-x64.tar.gz",
              "cpu": "llama-b<N>-bin-ubuntu-x64.tar.gz"},
    "Windows": {"cuda": "llama-b<N>-bin-win-cuda-<version>-x64.zip (with cudart-llama-bin-win-cuda-<version>-x64.zip)",
                "rocm": "llama-b<N>-bin-win-rocm-<version>-x64.zip",
                "vulkan": "llama-b<N>-bin-win-vulkan-x64.zip",
                "sycl": "llama-b<N>-bin-win-sycl-x64.zip",
                "openvino": "llama-b<N>-bin-win-openvino-x64.zip",
                "cpu": "llama-b<N>-bin-win-cpu-x64.zip"},
    "Darwin": {"metal": "llama-b<N>-bin-macos-arm64.tar.gz", "cpu": "llama-b<N>-bin-macos-x64.tar.gz"},
}
PACKAGE_COMMANDS = {("Darwin", "metal"): "brew install llama.cpp"}      # Homebrew's llama.cpp: Metal on Apple Silicon


@dataclass(frozen=True)
class Build:
    path: str
    backends: tuple[str, ...]                     # () = unknown (a static build)
    source: str                                   # path | conventional | folder | package
    version: int = 0                              # the b<N> build number when its path says it

    def to_dict(self) -> dict:
        return {**asdict(self), "backends": list(self.backends)}


@dataclass
class BuildChoice:
    build: Build | None
    backend: str                                  # the backend it is used for ("" = unknown / none)
    wanted: str                                   # the best backend for this computer ("" = no accelerator)
    builds: list[Build]
    missing: dict | None = None                   # the wanted backend has no build here: where to get one

    @property
    def matches(self) -> bool:
        return bool(self.build) and (not self.wanted or self.backend == self.wanted)

    def to_dict(self) -> dict:
        return {"binary": self.build.path if self.build else None, "backend": self.backend, "wanted": self.wanted,
                "matches": self.matches, "builds": [b.to_dict() for b in self.builds], "missing": self.missing}


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #

def discover_builds(build_dirs: list[str] | tuple[str, ...] = (), probe: HostProbe | None = None,
                    conventional: tuple[str, ...] = CONVENTIONAL) -> list[Build]:
    probe = probe or HostProbe()
    executable = "llama-server.exe" if probe.system == "Windows" else "llama-server"
    found: list[Build] = []
    seen: set[str] = set()

    def add(path: str | None, source: str) -> None:
        if not path or len(found) >= MAX_BUILDS:
            return
        real = os.path.realpath(os.path.expanduser(path))
        if real in seen or (source != "path" and not probe.executable(path)):   # the PATH's: found by which
            return
        seen.add(real)
        found.append(Build(path, classify(path, probe), source, _version(path)))

    add(probe.which("llama-server"), "path")
    for candidate in conventional:
        add(candidate, "conventional")
    for folder in build_dirs or ():
        for depth in FOLDER_DEPTH:
            for path in probe.glob(os.path.join(folder, depth, executable)):
                add(path, "folder")
    for pattern in PACKAGE_PLACES.get(probe.system, ()):
        for path in probe.glob(pattern):
            add(path, "package")
    return found


def classify(binary: str, probe: HostProbe | None = None) -> tuple[str, ...]:
    """The backends of the build at `binary` (see the module docstring); () = unknown."""
    probe = probe or HostProbe()
    folder = _parent(os.path.expanduser(binary))
    separator = "\\" if "\\" in folder and "/" not in folder else "/"
    names = probe.listdir(folder) + probe.listdir(f"{_parent(folder)}{separator}lib")
    found = [_backend(match.group(1)) for name in names for match in [LIBRARY.search(name)] if match]
    if found:
        return tuple(dict.fromkeys(found))
    lowered = binary.replace("\\", "/").lower()
    from_name = [backend for token, backend in NAME_TOKENS if token in lowered]
    if from_name:
        return tuple(dict.fromkeys(from_name))
    if probe.system == "Darwin" and ("/homebrew/" in lowered or lowered.startswith("/usr/local/")) \
            and probe.machine in ("arm64", "aarch64"):
        return ("metal",)                         # Homebrew's llama.cpp is built with Metal on Apple Silicon
    if any("ggml-cpu" in name for name in names):
        return ("cpu",)
    return ()


def _parent(path: str) -> str:
    """The folder of a path written with either separator (a Windows path read anywhere)."""
    return path[:max(path.rfind("/"), path.rfind("\\"), 0)]


def _backend(library: str) -> str:
    return "rocm" if library.lower() == "hip" else library.lower()


def _version(path: str) -> int:
    found = VERSION.findall(path.replace("\\", "/"))
    return int(found[-1]) if found else 0


# --------------------------------------------------------------------------- #
# Choice
# --------------------------------------------------------------------------- #

def wanted_backends(accelerators: list[Accelerator], preference: str = "auto") -> list[str]:
    """The backends to look for, best first: a set preference alone, else each accelerator's then the CPU."""
    preference = (preference or "auto").strip().lower()
    if preference in BACKENDS:                    # anything else (a typo) counts as auto
        return [preference]
    order: list[str] = []
    for accelerator in accelerators:
        order += [b for b in accelerator.backends() if b not in order]
    return [*order, "cpu"] if order else []


def choose_build(builds: list[Build], accelerators: list[Accelerator], preference: str = "auto",
                 system: str = "Linux") -> BuildChoice:
    wanted = wanted_backends(accelerators, preference)
    best = wanted[0] if wanted else ""
    if not builds:
        return BuildChoice(None, "", best, [], missing_build(best or "cpu", system))
    first = builds[0]
    forced = (preference or "auto").strip().lower() in BACKENDS                  # llamacpp.accelerator names one
    old = first if first.source in OLD_PICKS and not forced else None         # what find_binary chose before
    present = {backend for build in builds for backend in build.backends}
    for backend in wanted:
        matching = [b for b in builds if backend in b.backends]
        if not matching:
            continue
        if old is not None and (not old.backends or old in matching):
            pick = old                            # the old pick stays: it fits, or its backend is unknown
        else:
            pick = _newest(matching)
        used = backend if backend in pick.backends else ""
        return BuildChoice(pick, used, best, builds, None if best in present else missing_build(best, system))
    return BuildChoice(first, first.backends[0] if first.backends else "", best, builds,   # nothing fits: as before
                       missing_build(best, system) if best else None)


def _newest(builds: list[Build]) -> Build:
    """The build with the highest b<N> (the first found among equals)."""
    return max(builds, key=lambda b: (b.version, -builds.index(b)))


def missing_build(backend: str, system: str) -> dict | None:
    """Where the owner gets a build of `backend` (nothing is fetched by CarlEgid)."""
    if not backend:
        return None
    asset = ASSETS.get(system, {}).get(backend)
    return {"backend": backend, "releases_url": RELEASES_URL, "asset": asset or "",
            "package": PACKAGE_COMMANDS.get((system, backend), ""),
            "build_docs_url": BUILD_DOCS_URL, "prebuilt": bool(asset)}
