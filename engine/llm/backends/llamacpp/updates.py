"""
"Update llama.cpp" that asks first (2026-11-28, owner: "sì, ma chiede prima"; TODO OWN-2, UNS-D3). CarlEgid never
downloads on its own: the owner presses the button, sees what would come (the release, the files, their size, the
licence) and confirms; only then the official release build is fetched.

  latest_release()            GET api.github.com/repos/ggml-org/llama.cpp/releases/latest: {tag, number, url,
                              published, assets: [{name, size, url, digest}]} (only when the owner asks)
  offer(release, backend, system, machine, installed)
                              the assets of the build that suits this computer (ASSET_PATTERNS: the CUDA build with its
                              runtime on Windows, ROCm, Vulkan, SYCL, Metal, CPU), their total size, whether it is newer
                              than the build in use; None when the release has no build for it
  install(offer, confirm_bytes)
                              downloads them into managed_root()/<tag> (a .part file renamed when complete; the
                              SHA-256 the release lists is checked), unpacks them there (no path may leave the folder),
                              and returns the folder: the build discovery looks there by itself (builds.py "managed").
                              confirm_bytes must be the total the owner confirmed (a changed release asks again).

The builds live in the user's own folder, outside every repository and models folder; an older one is kept (the owner
removes it), so going back is a setting (llamacpp.binary) away. The licence of llama.cpp is MIT.
"""

from __future__ import annotations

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
from typing import Any

LATEST_URL = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
LICENCE = "MIT"
TIMEOUT_S = 60
# The release assets of each (system, backend): a main archive and, for CUDA on Windows, its runtime archive
ASSET_PATTERNS: dict[tuple[str, str], tuple[str, ...]] = {
    ("Linux", "cuda"): (r"^llama-b\d+-bin-ubuntu-cuda-[\d.]+-x64\.tar\.gz$",),
    ("Linux", "rocm"): (r"^llama-b\d+-bin-ubuntu-rocm-[\d.]+-x64\.tar\.gz$",),
    ("Linux", "vulkan"): (r"^llama-b\d+-bin-ubuntu-vulkan-x64\.tar\.gz$",),
    ("Linux", "sycl"): (r"^llama-b\d+-bin-ubuntu-sycl-fp16-x64\.tar\.gz$",),
    ("Linux", "cpu"): (r"^llama-b\d+-bin-ubuntu-x64\.tar\.gz$",),
    ("Windows", "cuda"): (r"^llama-b\d+-bin-win-cuda-[\d.]+-x64\.zip$", r"^cudart-llama-bin-win-cuda-[\d.]+-x64\.zip$"),
    ("Windows", "rocm"): (r"^llama-b\d+-bin-win-(?:rocm|hip)[\w.-]*-x64\.zip$",),
    ("Windows", "vulkan"): (r"^llama-b\d+-bin-win-vulkan-x64\.zip$",),
    ("Windows", "sycl"): (r"^llama-b\d+-bin-win-sycl-x64\.zip$",),
    ("Windows", "cpu"): (r"^llama-b\d+-bin-win-cpu-x64\.zip$",),
    ("Darwin", "metal"): (r"^llama-b\d+-bin-macos-arm64\.(?:tar\.gz|zip)$",),
    ("Darwin", "cpu"): (r"^llama-b\d+-bin-macos-x64\.(?:tar\.gz|zip)$",),
}


class UpdateError(RuntimeError):
    """No suitable build, a changed release, a failed download or check."""


def managed_root() -> Path:
    """Where CarlEgid keeps the builds the owner asked for (per user, per system)."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "CarlEgid" / "llama.cpp"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CarlEgid" / "llama.cpp"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "carlegid" / "llama.cpp"


def _get_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "CarlEgid-llamacpp-update"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as answer:      # noqa: S310 - a fixed https URL
        return json.loads(answer.read().decode("utf-8"))


def latest_release(fetch=_get_json) -> dict[str, Any]:
    data = fetch(LATEST_URL)
    tag = str(data.get("tag_name") or "")
    number = int(tag[1:]) if re.fullmatch(r"b\d+", tag) else 0
    assets = [{"name": str(a.get("name") or ""), "size": int(a.get("size") or 0),
               "url": str(a.get("browser_download_url") or ""), "digest": str(a.get("digest") or "")}
              for a in data.get("assets") or [] if isinstance(a, dict)]
    return {"tag": tag, "number": number, "url": str(data.get("html_url") or ""),
            "published": str(data.get("published_at") or ""), "assets": assets}


def offer(release: dict[str, Any], backend: str, system: str, installed: int = 0) -> dict[str, Any] | None:
    """The files of this computer's build in the release (every pattern must match one asset), or None."""
    patterns = ASSET_PATTERNS.get((system, backend))
    if not patterns:
        return None
    chosen = []
    for pattern in patterns:
        found = [a for a in release.get("assets") or [] if re.match(pattern, a["name"])]
        if not found:
            return None
        chosen.append(sorted(found, key=lambda a: a["name"])[-1])       # the newest CUDA version when several
    total = sum(a["size"] for a in chosen)
    return {"tag": release["tag"], "number": release["number"], "backend": backend, "system": system,
            "assets": chosen, "bytes": total, "licence": LICENCE, "release_url": release.get("url", ""),
            "newer": release["number"] > int(installed or 0), "installed": int(installed or 0),
            "target": str(managed_root() / release["tag"])}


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


def install(proposal: dict[str, Any], confirm_bytes: int) -> Path:
    if int(confirm_bytes) != int(proposal["bytes"]):
        raise UpdateError("the release changed since you confirmed it: look at it again")
    folder = Path(proposal["target"])
    folder.mkdir(parents=True, exist_ok=True)
    for asset in proposal["assets"]:
        archive = _download(asset, folder)
        unpack(archive, folder)
        archive.unlink(missing_ok=True)                 # the unpacked build stays; the archive is not needed
    binaries = list(folder.rglob("llama-server.exe" if proposal["system"] == "Windows" else "llama-server"))
    if not binaries:
        shutil.rmtree(folder, ignore_errors=True)
        raise UpdateError("the archive holds no llama-server: nothing installed")
    if proposal["system"] != "Windows":
        for binary in binaries:
            binary.chmod(binary.stat().st_mode | 0o111)
    return folder


__all__ = ["ASSET_PATTERNS", "LICENCE", "UpdateError", "install", "latest_release", "managed_root", "offer", "unpack"]
