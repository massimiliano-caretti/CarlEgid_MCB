"""
"Update llama.cpp" that asks first (2026-11-28, owner: "sì, ma chiede prima"; TODO OWN-2, UNS-D3), and the first build
of a computer that has none (STR-1, 2026-12-09: the installer's plan and the first-run guide). CarlEgid never
downloads on its own: the owner sees what would come (the release, the files, their size, the licence) and confirms;
only then the official release build is fetched.

  latest_release()            the newest official build: GET api.github.com/repos/ggml-org/llama.cpp/releases/latest
                              when it carries the build archives. Since 2026-12 that release is a version (v1.1.1)
                              whose only file, nightly-tag.txt, names the b<N> build it was made from: that build is
                              read from releases/tags/b<N>; failing that, the newest b<N> release of the list.
                              {tag, number, url, published, version, assets: [{name, size, url, digest}]}
  offer(release, backend, system, installed, machine, cuda_max, runtime)
                              the assets of the build that suits this computer (ASSET_PATTERNS on x64 and macOS,
                              ARM64_ASSET_PATTERNS on Linux ARM64, such as DGX Spark, and Windows on ARM), their total
                              size, whether it is newer than the build in use; None when the release has no build for
                              it. A CUDA build: the newest CUDA version the driver runs (cuda_max, from nvidia-smi),
                              with the CUDA runtime archive on Windows, and on Linux when runtime=True (no CUDA runtime
                              libraries on the computer: cuda_runtime_present)
  first_offer(release, backends, ...)
                              the offer of the first backend, in the order given, that the release has a build for
  install(offer, confirm_bytes)
                              downloads them into managed_root()/<tag> (a .part file renamed when complete; the
                              SHA-256 the release lists is checked), unpacks them there (no path may leave the folder),
                              and returns the folder: the build discovery looks there by itself (builds.py "managed").
                              confirm_bytes must be the total the owner confirmed (a changed release asks again). A
                              folder that already holds a llama-server is never written into: that build may be in use.

The builds live in the user's own folder, outside every repository and models folder; an older one is kept (the owner
removes it), so going back is a setting (llamacpp.binary) away. The licence of llama.cpp is MIT. Standard library
only: the installer (scripts/install/llamacpp_step.py) loads this module before CarlEgid's environments exist.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

API = "https://api.github.com/repos/ggml-org/llama.cpp/releases"
LATEST_URL = f"{API}/latest"
TAG_URL = API + "/tags/{tag}"
LIST_URL = f"{API}?per_page=30"
NIGHTLY_TAG_FILE = "nightly-tag.txt"              # a versioned release's pointer to the b<N> build it was made from
BUILD_ASSET = re.compile(r"^llama-b\d+-bin-")
BUILD_TAG = re.compile(r"b\d+")
LICENCE = "MIT"
TIMEOUT_S = 60
CUDA = r"cuda-(?P<cuda>[\d.]+)"                   # the CUDA version an archive was built with
# The release assets of each (system, backend) on x64 and macOS: a main archive and, for CUDA on Windows, its runtime
ASSET_PATTERNS: dict[tuple[str, str], tuple[str, ...]] = {
    ("Linux", "cuda"): (rf"^llama-b\d+-bin-ubuntu-{CUDA}-x64\.tar\.gz$",),
    ("Linux", "rocm"): (r"^llama-b\d+-bin-ubuntu-rocm-[\d.]+-x64\.tar\.gz$",),
    ("Linux", "vulkan"): (r"^llama-b\d+-bin-ubuntu-vulkan-x64\.tar\.gz$",),
    ("Linux", "sycl"): (r"^llama-b\d+-bin-ubuntu-sycl-fp16-x64\.tar\.gz$",),
    ("Linux", "openvino"): (r"^llama-b\d+-bin-ubuntu-openvino-[\d.]+-x64\.tar\.gz$",),
    ("Linux", "cpu"): (r"^llama-b\d+-bin-ubuntu-x64\.tar\.gz$",),
    ("Windows", "cuda"): (rf"^llama-b\d+-bin-win-{CUDA}-x64\.zip$", rf"^cudart-llama-bin-win-{CUDA}-x64\.zip$"),
    ("Windows", "rocm"): (r"^llama-b\d+-bin-win-(?:rocm|hip)[\w.-]*-x64\.zip$",),
    ("Windows", "vulkan"): (r"^llama-b\d+-bin-win-vulkan-x64\.zip$",),
    ("Windows", "sycl"): (r"^llama-b\d+-bin-win-sycl-x64\.zip$",),
    ("Windows", "openvino"): (r"^llama-b\d+-bin-win-openvino-[\d.]+-x64\.zip$",),
    ("Windows", "cpu"): (r"^llama-b\d+-bin-win-cpu-x64\.zip$",),
    ("Darwin", "metal"): (r"^llama-b\d+-bin-macos-arm64\.(?:tar\.gz|zip)$",),
    ("Darwin", "cpu"): (r"^llama-b\d+-bin-macos-x64\.(?:tar\.gz|zip)$",),
}
# ARM64, as release b13095 names them (read 2026-12-09): Linux (DGX Spark: CUDA) and Windows on ARM; macOS is above
ARM64_ASSET_PATTERNS: dict[tuple[str, str], tuple[str, ...]] = {
    ("Linux", "cuda"): (rf"^llama-b\d+-bin-ubuntu-{CUDA}-arm64\.tar\.gz$",),
    ("Linux", "vulkan"): (r"^llama-b\d+-bin-ubuntu-vulkan-arm64\.tar\.gz$",),
    ("Linux", "cpu"): (r"^llama-b\d+-bin-ubuntu-arm64\.tar\.gz$",),
    ("Windows", "cuda"): (rf"^llama-b\d+-bin-win-{CUDA}-arm64\.zip$", rf"^cudart-llama-bin-win-{CUDA}-arm64\.zip$"),
    ("Windows", "vulkan"): (r"^llama-b\d+-bin-win-vulkan-arm64\.zip$",),
    ("Windows", "cpu"): (r"^llama-b\d+-bin-win-cpu-arm64\.zip$",),
}
# The CUDA runtime of a Linux CUDA build (cuBLAS and the rest, about 0.5 GB): fetched only when the computer has none
LINUX_CUDA_RUNTIME = {False: rf"^cudart-llama-b\d+-bin-ubuntu-{CUDA}-x64\.tar\.gz$",
                      True: rf"^cudart-llama-b\d+-bin-ubuntu-{CUDA}-arm64\.tar\.gz$"}
ARM64 = ("arm64", "aarch64")
CUDA_LIBRARY_DIRS = ("/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu", "/usr/lib64", "/usr/lib",
                     "/usr/local/cuda/lib64", "/usr/local/cuda/targets/*/lib", "/usr/local/cuda-*/lib64")


class UpdateError(RuntimeError):
    """No suitable build, a changed release, a failed download or check, a build already there."""


def managed_root() -> Path:
    """Where CarlEgid keeps the builds the owner asked for (per user, per system)."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CarlEgid" / "llama.cpp"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CarlEgid" / "llama.cpp"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "carlegid" / "llama.cpp"


# --------------------------------------------------------------------------- #
# The release
# --------------------------------------------------------------------------- #

def _get_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "CarlEgid-llamacpp-update"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as answer:      # noqa: S310 - a fixed https URL
        return json.loads(answer.read().decode("utf-8"))


def _get_text(url: str) -> str:
    """A short text file of a release (nightly-tag.txt: a few bytes; at most 256 are read)."""
    request = urllib.request.Request(url, headers={"User-Agent": "CarlEgid-llamacpp-update"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as answer:      # noqa: S310 - a github.com release URL
        return answer.read(256).decode("utf-8", errors="replace")


def _has_builds(data: Any) -> bool:
    return isinstance(data, dict) and any(BUILD_ASSET.match(str(a.get("name") or ""))
                                          for a in data.get("assets") or [] if isinstance(a, dict))


def _nightly_of(data: dict, fetch: Callable[[str], Any], read_text: Callable[[str], str]) -> dict | None:
    """The b<N> release a versioned release names in its nightly-tag.txt; None when it names none or cannot be read."""
    pointer = next((a for a in data.get("assets") or [] if isinstance(a, dict)
                    and a.get("name") == NIGHTLY_TAG_FILE), None)
    if pointer is None:
        return None
    try:
        tag = read_text(str(pointer.get("browser_download_url") or "")).strip()
        if not BUILD_TAG.fullmatch(tag):
            return None
        found = fetch(TAG_URL.format(tag=tag))
    except (OSError, ValueError):
        return None
    return found if _has_builds(found) else None


def _newest_build(fetch: Callable[[str], Any]) -> dict | None:
    listed = fetch(LIST_URL)
    return next((item for item in listed or [] if isinstance(item, dict) and not item.get("draft")
                 and BUILD_TAG.fullmatch(str(item.get("tag_name") or "")) and _has_builds(item)), None)


def latest_release(fetch=_get_json, read_text=_get_text) -> dict[str, Any]:
    data = fetch(LATEST_URL)
    version = ""
    if not _has_builds(data):                     # a versioned release: its build lives on a b<N> release
        version = str((data or {}).get("tag_name") or "")
        data = _nightly_of(data or {}, fetch, read_text) or _newest_build(fetch) or data or {}
    tag = str(data.get("tag_name") or "")
    number = int(tag[1:]) if BUILD_TAG.fullmatch(tag) else 0
    assets = [{"name": str(a.get("name") or ""), "size": int(a.get("size") or 0),
               "url": str(a.get("browser_download_url") or ""), "digest": str(a.get("digest") or "")}
              for a in data.get("assets") or [] if isinstance(a, dict)]
    return {"tag": tag, "number": number, "url": str(data.get("html_url") or ""),
            "published": str(data.get("published_at") or ""), "version": version, "assets": assets}


# --------------------------------------------------------------------------- #
# The offer
# --------------------------------------------------------------------------- #

def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text or ""))


def patterns_for(system: str, backend: str, machine: str = "", runtime: bool = False) -> tuple[str, ...]:
    """The asset patterns of a (system, backend, processor); () when the releases have no such build."""
    arm = (machine or "").lower() in ARM64 and system != "Darwin"
    found = (ARM64_ASSET_PATTERNS if arm else ASSET_PATTERNS).get((system, backend), ())
    if found and runtime and (system, backend) == ("Linux", "cuda"):
        found = (*found, LINUX_CUDA_RUNTIME[arm])
    return found


def _pick(assets: list[dict], pattern: str, cuda: str, cuda_max: str) -> dict | None:
    """The asset matching `pattern`: of the CUDA version `cuda` when given, else the newest the driver runs."""
    found = [(a, re.match(pattern, a["name"])) for a in assets]
    found = [(a, m.groupdict().get("cuda") or "") for a, m in found if m]
    if cuda:
        found = [(a, v) for a, v in found if v == cuda]
    elif cuda_max and any(v for _, v in found):
        runnable = [(a, v) for a, v in found if _version(v)[:2] <= _version(cuda_max)[:2]]
        found = runnable or []
    if not found:
        return None
    return max(found, key=lambda item: (_version(item[1]), item[0]["name"]))[0]


def offer(release: dict[str, Any], backend: str, system: str, installed: int = 0, machine: str = "",
          cuda_max: str = "", runtime: bool = False) -> dict[str, Any] | None:
    """The files of this computer's build in the release (every pattern must match one asset), or None."""
    patterns = patterns_for(system, backend, machine, runtime)
    if not patterns:
        return None
    assets = list(release.get("assets") or [])
    chosen: list[dict] = []
    cuda = ""
    for pattern in patterns:                      # the main archive first: its CUDA version binds the runtime's
        asset = _pick(assets, pattern, cuda, cuda_max)
        if asset is None:
            return None
        cuda = cuda or (re.match(pattern, asset["name"]).groupdict().get("cuda") or "")
        chosen.append(asset)
    total = sum(a["size"] for a in chosen)
    return {"tag": release["tag"], "number": release["number"], "backend": backend, "system": system,
            "assets": chosen, "bytes": total, "licence": LICENCE, "release_url": release.get("url", ""),
            "newer": release["number"] > int(installed or 0), "installed": int(installed or 0),
            "target": str(managed_root() / release["tag"]), "cuda": cuda, "version": release.get("version", "")}


def first_offer(release: dict[str, Any], backends: list[str] | tuple[str, ...], system: str, installed: int = 0,
                machine: str = "", cuda_max: str = "", runtime: bool = False) -> dict[str, Any] | None:
    """The offer of the first backend (best first) the release has a build of; None when it has none of them."""
    for backend in backends:
        found = offer(release, backend, system, installed, machine, cuda_max, runtime)
        if found is not None:
            return found
    return None


def driver_cuda(nvidia_smi_text: str) -> str:
    """The highest CUDA version the NVIDIA driver runs, from the header of plain `nvidia-smi` ("" = not said)."""
    found = re.search(r"CUDA Version:\s*([\d.]+)", nvidia_smi_text or "")
    return found.group(1) if found else ""


def cuda_runtime_present(major: str, dirs: tuple[str, ...] = CUDA_LIBRARY_DIRS, extra: str = "") -> bool:
    """libcudart and libcublas of that CUDA major version are installed (Linux): the build needs no runtime archive.
    extra: LD_LIBRARY_PATH-style folders, looked at too."""
    if not major:
        return False
    folders = [*dirs, *(part for part in (extra or "").split(os.pathsep) if part)]

    def found(library: str) -> bool:
        return any(glob.glob(os.path.join(folder, f"{library}.so.{major}*")) for folder in folders)
    return found("libcudart") and found("libcublas")


# --------------------------------------------------------------------------- #
# Download and install
# --------------------------------------------------------------------------- #

def _download(asset: dict[str, Any], folder: Path) -> Path:
    target = folder / asset["name"]
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    request = urllib.request.Request(asset["url"], headers={"User-Agent": "CarlEgid-llamacpp-update"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as answer, open(part, "wb") as out:   # noqa: S310
        while chunk := answer.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
    if part.stat().st_size != asset["size"]:
        part.unlink(missing_ok=True)
        raise UpdateError(f"{asset['name']}: {part.stat().st_size if part.exists() else 0} bytes, expected {asset['size']}")
    expected = asset.get("digest", "")
    if expected.startswith("sha256:") and expected[7:].lower() != digest.hexdigest():
        part.unlink(missing_ok=True)
        raise UpdateError(f"{asset['name']}: its SHA-256 differs from the one the release lists")
    part.replace(target)
    return target


def _inside(folder: Path, name: str) -> bool:
    resolved = (folder / name).resolve()
    return resolved == folder.resolve() or folder.resolve() in resolved.parents


def unpack(archive: Path, folder: Path) -> None:
    """Unpacks into `folder`; an entry that would land outside it refuses the archive (zip: checked first; tar: the
    standard "data" filter)."""
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zipped:
            if any(not _inside(folder, info.filename) for info in zipped.infolist()):
                raise UpdateError(f"{archive.name}: a path leaves the folder")
            zipped.extractall(folder)
        return
    try:
        with tarfile.open(archive) as tarred:
            tarred.extractall(folder, filter="data")    # no absolute path, no "..", no link leaving the folder
    except tarfile.FilterError as exc:
        raise UpdateError(f"{archive.name}: {exc}") from exc


def _servers(folder: Path, system: str) -> list[Path]:
    return list(folder.rglob("llama-server.exe" if system == "Windows" else "llama-server")) if folder.is_dir() else []


def install(proposal: dict[str, Any], confirm_bytes: int) -> Path:
    if int(confirm_bytes) != int(proposal["bytes"]):
        raise UpdateError("the release changed since you confirmed it: look at it again")
    folder = Path(proposal["target"])
    if _servers(folder, proposal["system"]):      # never replaced: a running server may be using that build
        raise UpdateError(f"{proposal['tag']} is already installed in {folder}: nothing was replaced")
    folder.mkdir(parents=True, exist_ok=True)
    for asset in proposal["assets"]:
        archive = _download(asset, folder)
        unpack(archive, folder)
        archive.unlink(missing_ok=True)                 # the unpacked build stays; the archive is not needed
    binaries = _servers(folder, proposal["system"])
    if not binaries:
        shutil.rmtree(folder, ignore_errors=True)
        raise UpdateError("the archive holds no llama-server: nothing installed")
    if proposal["system"] != "Windows":
        for binary in binaries:
            binary.chmod(binary.stat().st_mode | 0o111)
    return folder


__all__ = ["ARM64_ASSET_PATTERNS", "ASSET_PATTERNS", "LICENCE", "UpdateError", "cuda_runtime_present", "driver_cuda",
           "first_offer", "install", "latest_release", "managed_root", "offer", "patterns_for", "unpack"]
