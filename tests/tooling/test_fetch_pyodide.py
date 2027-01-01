"""
The one-time Pyodide download (scripts/install/fetch_pyodide.py, docs/ARTIFACTS.md §7 "Run"), offline: a small fake
release archive and a fake pin stand in for the real ones.
  - the archive is refused unless its SHA-256 is the recorded one (nothing installed);
  - only bare regular files are copied out (no "..", no links, no folders), never the launchers or maps; the core
    files and the chosen packages with what they need, each checked against the lock file; a package the lock does
    not name is left out; the copy appears in one rename and the download folder is removed;
  - a package whose bytes differ from the lock refuses the whole install;
  - the download stops when it grows past the release's size.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT / "scripts" / "install" / "fetch_pyodide.py"
CORE = ("pyodide.js", "pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip")


def _module():
    spec = importlib.util.spec_from_file_location("fetch_pyodide_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _archive(path: Path, tamper: bool = False) -> str:
    wheels = {"numpy-2.whl": b"numpy bytes", "pandas-3.whl": b"pandas bytes", "scipy-1.whl": b"scipy bytes",
              "pytest-8.whl": b"an old build"}
    lock = {"packages": {
        "numpy": {"file_name": "numpy-2.whl", "depends": [], "sha256": hashlib.sha256(wheels["numpy-2.whl"]).hexdigest()},
        "pandas": {"file_name": "pandas-3.whl", "depends": ["numpy"],
                   "sha256": hashlib.sha256(b"other" if tamper else wheels["pandas-3.whl"]).hexdigest()},
        "scipy": {"file_name": "scipy-1.whl", "depends": ["numpy"], "sha256": hashlib.sha256(b"scipy bytes").hexdigest()},
    }}
    with tarfile.open(path, "w:bz2") as tar:
        def add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name in CORE:
            add(f"pyodide/{name}", name.encode())
        add("pyodide/pyodide-lock.json", json.dumps(lock).encode())
        for name, data in wheels.items():
            add(f"pyodide/{name}", data)
        add("pyodide/numpy-2.whl.metadata", b"meta")
        add("pyodide/python.exe", b"launcher")
        add("pyodide/pyodide.js.map", b"map")
        add("pyodide/../evil.js", b"evil")
        link = tarfile.TarInfo("pyodide/link.js")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(link)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pin(sha: str, size: int = 10_000) -> SimpleNamespace:
    return SimpleNamespace(FOLDER="pyodide", VERSION="9.9.9", ARCHIVE_NAME="pyodide-9.9.9.tar.bz2",
                           ARCHIVE_URL="https://example.invalid/pyodide.tar.bz2", ARCHIVE_SHA256=sha, ARCHIVE_BYTES=size,
                           PACKAGES=("pandas",), REQUIRED=CORE + ("pyodide-lock.json",))


def test_a_verified_archive_gives_the_core_and_the_chosen_packages_only(tmp_path):
    fetch = _module()
    archive = tmp_path / "release.tar.bz2"
    sha = _archive(archive)
    final = fetch.install(tmp_path / "data", archive=archive, pin=_pin(sha))
    names = sorted(path.name for path in final.iterdir())
    assert names == sorted(CORE + ("pyodide-lock.json", "numpy-2.whl", "numpy-2.whl.metadata", "pandas-3.whl"))
    assert final == tmp_path / "data" / "pyodide" / "9.9.9"
    assert not (tmp_path / "data" / "evil.js").exists() and not any((tmp_path / "data" / "pyodide").glob(".download-*"))
    assert fetch.install(tmp_path / "data", archive=archive, pin=_pin(sha)) == final       # already there: untouched
    every = fetch.install(tmp_path / "all", archive=archive, pin=_pin(sha), every=True)
    assert (every / "scipy-1.whl").is_file() and not (every / "pytest-8.whl").exists()


def test_a_wrong_checksum_or_a_tampered_package_installs_nothing(tmp_path):
    fetch = _module()
    archive = tmp_path / "release.tar.bz2"
    _archive(archive)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        fetch.install(tmp_path / "data", archive=archive, pin=_pin("0" * 64))
    tampered = tmp_path / "tampered.tar.bz2"
    sha = _archive(tampered, tamper=True)
    with pytest.raises(ValueError, match="pandas-3.whl"):
        fetch.install(tmp_path / "data", archive=tampered, pin=_pin(sha))
    assert not (tmp_path / "data" / "pyodide" / "9.9.9").exists()
    assert [path.name for path in (tmp_path / "data" / "pyodide").iterdir()] == []
    assert fetch.main(["--data-dir", str(tmp_path / "none"), "--archive", str(tmp_path / "missing.tar.bz2")]) == 1


def test_the_download_stops_when_it_grows_past_the_release(tmp_path):
    fetch = _module()

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    with pytest.raises(ValueError, match="larger"):
        fetch.download("https://example.invalid/x", tmp_path / "x", 10, opener=lambda request, timeout: Answer(b"y" * 100))
    fetch.download("https://example.invalid/x", tmp_path / "ok", 100, opener=lambda request, timeout: Answer(b"y" * 100))
    assert (tmp_path / "ok").read_bytes() == b"y" * 100
