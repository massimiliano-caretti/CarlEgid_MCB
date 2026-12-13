"""
Fetch Pyodide once, for the "Run" button of code artifacts (docs/ARTIFACTS.md §7 "Run"): Python runs in the browser,
offline, from the artifacts origin; nothing is ever loaded from a CDN at run time.

    python scripts/install/fetch_pyodide.py [--data-dir DIR] [--all] [--archive FILE] [--keep-archive] [--force]

  - downloads the pinned release (engine/assistant/artifacts/run/pyodide.py: VERSION, ARCHIVE_URL, ARCHIVE_SHA256,
    about 340 MB) from the official GitHub release into a NEW, empty folder <data_dir>/pyodide/.download-<time>/ and
    refuses it unless its SHA-256 is the one recorded there (--archive FILE: a copy downloaded before, checked the same);
  - reads the archive as data only: its regular files are copied out by their bare names (no folders, no links, no
    "..", nothing run, no extractall), the core files and the packages numpy, pandas, matplotlib and micropip with
    what they need (--all: every package of the release, a few hundred MB more); every package file is checked again
    against the SHA-256 the release's own pyodide-lock.json gives it;
  - puts the result in <data_dir>/pyodide/<VERSION>/ in one rename, so a half-done copy is never served, and removes
    the download (--keep-archive keeps it, e.g. to install a second copy with --archive and no network).

Standard library only; the engine is not imported (the one module with the pinned release is loaded by its path).
The files are served as static bytes by the engine; nothing of them is ever run by Python.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PINNED = ROOT / "engine" / "assistant" / "artifacts" / "run" / "pyodide.py"
CHUNK = 1024 * 1024
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,200}$")
# never served: Node.js / command-line launchers, the demo consoles, type and source maps
LEFT_OUT = {"python", "python.exe", "python.bat", "python_cli_entry.mjs", "console.html", "console-v2.html"}
LEFT_OUT_SUFFIXES = (".d.ts", ".map")
PACKAGE_SUFFIXES = (".whl", ".zip", ".tar")              # a package file: kept only when the lock names it and it is chosen
CORE_ARCHIVES = {"python_stdlib.zip"}
TIMEOUT_S = 60


def pinned():
    """The module that records the release (loaded by its path: no engine package runs)."""
    spec = importlib.util.spec_from_file_location("carlegid_pyodide_pin", PINNED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, target: Path, expected_bytes: int, opener=urllib.request.urlopen) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "carlegid-fetch-pyodide"})
    done, shown = 0, 0.0
    with opener(request, timeout=TIMEOUT_S) as answer, target.open("wb") as handle:
        for block in iter(lambda: answer.read(CHUNK), b""):
            handle.write(block)
            done += len(block)
            if done > expected_bytes * 1.1:
                raise ValueError("the download is larger than the release's archive: stopped")
            if time.monotonic() - shown > 2:
                shown = time.monotonic()
                print(f"  {done / 1e6:7.1f} / {expected_bytes / 1e6:.1f} MB", flush=True)


def wanted_packages(lock: dict, names, every: bool) -> dict[str, dict]:
    """{file name: lock entry} of the packages kept: `names` and everything they depend on (every: all of them)."""
    packages = {str(key).lower(): value for key, value in (lock.get("packages") or {}).items()}
    if every:
        chosen = set(packages)
    else:
        chosen, todo = set(), [name.lower() for name in names]
        while todo:
            name = todo.pop()
            if name in chosen or name not in packages:
                continue
            chosen.add(name)
            todo.extend(str(dep).lower() for dep in packages[name].get("depends") or ())
    return {packages[name]["file_name"]: packages[name] for name in chosen if packages[name].get("file_name")}


def extract(archive: Path, staging: Path) -> list[str]:
    """The archive's regular files copied out by their bare names (anything else skipped); the names copied."""
    copied = []
    with tarfile.open(archive, "r:bz2") as tar:
        for member in tar:
            parts = member.name.split("/")
            name = parts[-1]
            # only "pyodide/<name>": a deeper, an upper ("../") or an absolute path is not part of the release
            if not member.isreg() or len(parts) != 2 or parts[0] != "pyodide" or not NAME.match(name) or ".." in name:
                continue
            source = tar.extractfile(member)
            if source is None:
                continue
            with source, (staging / name).open("wb") as handle:
                shutil.copyfileobj(source, handle, CHUNK)
            copied.append(name)
    return copied


def keep(staging: Path, names: list[str], lock: dict, packages, every: bool) -> list[str]:
    """The files of the copy: the core ones and the chosen packages, each package checked against the lock."""
    chosen = wanted_packages(lock, packages, every)
    kept = []
    for name in names:
        if name in LEFT_OUT or name.endswith(LEFT_OUT_SUFFIXES):
            continue
        package = name.removesuffix(".metadata")
        if package.endswith(PACKAGE_SUFFIXES) and package not in CORE_ARCHIVES:
            entry = chosen.get(package)          # a package the lock does not name (an older build left in) is out
            if entry is None:
                continue
            if name == package and sha256_of(staging / name) != str(entry.get("sha256", "")).lower():
                raise ValueError(f"{name}: its SHA-256 is not the one pyodide-lock.json gives")
        kept.append(name)
    missing = sorted(set(chosen) - set(kept))
    if missing:
        raise ValueError(f"the archive lacks packages its lock file names: {', '.join(missing[:5])}")
    return kept


def install(data_dir: Path, *, every: bool = False, archive: Path | None = None, keep_archive: bool = False,
            force: bool = False, opener=urllib.request.urlopen, pin=None) -> Path:
    pin = pin or pinned()
    home = data_dir / pin.FOLDER
    final = home / pin.VERSION
    if final.exists() and not force and all((final / name).is_file() for name in pin.REQUIRED):
        print(f"Pyodide {pin.VERSION} is already in {final}")
        return final
    stamp = time.strftime("%Y%m%d-%H%M%S")
    home.mkdir(parents=True, exist_ok=True)
    work = home / f".download-{stamp}"
    work.mkdir()                                          # a new, empty folder for the untrusted download
    try:
        if archive is None:
            target = work / pin.ARCHIVE_NAME
            print(f"Downloading {pin.ARCHIVE_URL} ({pin.ARCHIVE_BYTES / 1e6:.0f} MB)")
            download(pin.ARCHIVE_URL, target, pin.ARCHIVE_BYTES, opener)
        else:
            target = archive
        found = sha256_of(target)
        if found != pin.ARCHIVE_SHA256:
            raise ValueError(f"SHA-256 mismatch: expected {pin.ARCHIVE_SHA256}, got {found}; nothing installed")
        print("SHA-256 verified; extracting")
        if keep_archive and archive is None:                # kept at once: a later failure does not lose it
            kept_archive = home / pin.ARCHIVE_NAME
            target.replace(kept_archive)
            target = kept_archive
            print(f"The archive is kept in {kept_archive}")
        staging = work / "files"
        staging.mkdir()
        names = extract(target, staging)
        lock = json.loads((staging / "pyodide-lock.json").read_text(encoding="utf-8"))
        kept = keep(staging, names, lock, pin.PACKAGES, every)
        ready = home / f".ready-{stamp}"
        ready.mkdir()
        for name in kept:
            (staging / name).replace(ready / name)
        missing = [name for name in pin.REQUIRED if not (ready / name).is_file()]
        if missing:
            raise ValueError(f"the archive lacks Pyodide's core files: {', '.join(missing)}")
        if final.exists():
            shutil.rmtree(final)
        ready.replace(final)
        size = sum(path.stat().st_size for path in final.iterdir())
        print(f"Pyodide {pin.VERSION}: {len(kept)} files, {size / 1e6:.1f} MB in {final}")
        return final
    finally:
        shutil.rmtree(work, ignore_errors=True)
        for leftover in home.glob(f".ready-{stamp}"):
            shutil.rmtree(leftover, ignore_errors=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data", help="CarlEgid's data folder (paths.data_dir)")
    parser.add_argument("--all", action="store_true", help="keep every package of the release")
    parser.add_argument("--archive", type=Path, help="a copy of the release archive downloaded before")
    parser.add_argument("--keep-archive", action="store_true", help="keep the downloaded archive")
    parser.add_argument("--force", action="store_true", help="install again over a copy already there")
    args = parser.parse_args(argv)
    try:
        install(args.data_dir.expanduser().resolve(), every=args.all, archive=args.archive,
                keep_archive=args.keep_archive, force=args.force)
    except (OSError, ValueError, tarfile.TarError) as error:
        print(f"Pyodide was not installed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
