"""
The notebook kind's cell editor is a bundle BUILT from pinned npm packages (scripts/dev/vendor_codemirror/, VENDOR.md): the
inputs pin exact versions, the lock carries each package's published integrity, the install runs no package script,
every bundled package is named with its licence, and the page's adapter uses only what the bundle exports. The rebuild
itself (a download from the registry) runs only when asked: CARLEGID_REBUILD_CODEMIRROR=1.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.assistant.artifacts.kinds import vendored
from engine.assistant.artifacts.kinds.base import ASSETS

BUILD = Path(__file__).resolve().parents[5] / "scripts" / "dev" / "vendor_codemirror"


def _lock() -> dict:
    return json.loads((BUILD / "package-lock.json").read_text(encoding="utf-8"))


def test_the_inputs_are_pinned_and_the_install_runs_nothing():
    package = json.loads((BUILD / "package.json").read_text(encoding="utf-8"))
    pins = {**package["dependencies"], **package["devDependencies"]}
    assert all(re.fullmatch(r"\d+\.\d+\.\d+", version) for version in pins.values()), pins
    packages = {path: info for path, info in _lock()["packages"].items() if path}
    assert all(info.get("integrity", "").startswith("sha512-") for info in packages.values())
    assert all(info["resolved"].startswith("https://registry.npmjs.org/") for info in packages.values())
    for name, version in pins.items():
        assert packages[f"node_modules/{name}"]["version"] == version
    script = (BUILD / "build.sh").read_text(encoding="utf-8")
    assert "npm ci --ignore-scripts" in script and "two builds differ" in script


def test_every_bundled_package_is_named_with_its_licence():
    notice = (vendored.VENDOR / "NOTICE-codemirror-bundled.txt").read_text(encoding="utf-8")
    bundled = {path.removeprefix("node_modules/"): info for path, info in _lock()["packages"].items()
               if path and not info.get("dev")}
    assert len(bundled) == 17
    for name, info in bundled.items():
        assert info["license"] == "MIT" and f"{name} {info['version']} (MIT)" in notice
    assert "Permission is hereby granted" in notice
    listing = (vendored.VENDOR / "VENDOR.md").read_text(encoding="utf-8")
    assert all(f"{name.split('/')[-1]} {info['version']}" in listing for name, info in bundled.items())


def test_the_adapter_uses_only_what_the_bundle_exports():
    exported = set()
    for line in (BUILD / "entry.js").read_text(encoding="utf-8").splitlines():
        found = re.match(r"export \{ (.+) \} from ", line)
        if found:
            exported |= {name.strip() for name in found.group(1).split(",")}
    used = set(re.findall(r"\bCM\.(\w+)", (ASSETS / "notebook_editor.js").read_text(encoding="utf-8")))
    assert used and used <= exported, used - exported


@pytest.mark.skipif(os.environ.get("CARLEGID_REBUILD_CODEMIRROR") != "1" or shutil.which("npm") is None,
                    reason="the rebuild downloads the packages: CARLEGID_REBUILD_CODEMIRROR=1")
def test_a_rebuild_gives_the_vendored_bytes(tmp_path):
    done = subprocess.run(["bash", str(BUILD / "build.sh"), str(tmp_path / "build")], capture_output=True, text=True,
                          timeout=900)
    assert done.returncode == 0, done.stderr[-2000:]
    built = (tmp_path / "build" / "dist" / "codemirror.min.js").read_bytes()
    assert hashlib.sha256(built).hexdigest() == vendored.SHA256[vendored.FILES["codemirror"]]
