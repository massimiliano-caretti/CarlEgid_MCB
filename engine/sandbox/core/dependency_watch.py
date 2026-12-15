"""Dependency changes made by a run (site-packages, node_modules, manifests of Python, Node, Rust, Go, Java, Ruby, PHP,
Swift, Dart, Elixir, Julia and R)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    pass



# ---------------------------------------------------------------------------
# Dependency changes (manifests, lockfiles, installed packages of the project)
# ---------------------------------------------------------------------------

MANIFESTS = ("requirements.txt", "requirements-dev.txt", "dev-requirements.txt", "pyproject.toml", "setup.cfg", "setup.py",
             "Pipfile", "Pipfile.lock", "poetry.lock", "uv.lock", "pdm.lock", "environment.yml", "environment.yaml",
             "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb", "Cargo.toml", "Cargo.lock",
             "go.mod", "go.sum", "pom.xml", "build.gradle", "build.gradle.kts", "gradle.lockfile", "packages.lock.json",
             "Gemfile", "Gemfile.lock", "composer.json", "composer.lock", "conanfile.txt", "vcpkg.json", "mix.exs",
             "mix.lock", "Package.swift", "Package.resolved", "pubspec.yaml", "pubspec.lock", "deno.json", "deno.lock",
             # Julia (Project.toml + Manifest.toml: the full record of an environment, also under their Julia* names)
             # and R (renv.lock; a package's DESCRIPTION): a CodiCEBook environment notices its own changes too
             "Project.toml", "Manifest.toml", "JuliaProject.toml", "JuliaManifest.toml", "renv.lock", "DESCRIPTION")
VENV_NAMES = (".venv", "venv", "env", ".env")
MAX_LISTED_PACKAGES = 5000


def _hash(path: Path) -> str | None:
    try:
        info = path.stat()
        if info.st_size > 20 * 2**20:
            return f"size:{info.st_size}:{info.st_mtime_ns}"
        return hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _site_packages(root: Path) -> dict[str, str]:
    packages: dict[str, str] = {}
    for venv in VENV_NAMES:
        base = root / venv
        if not (base / "pyvenv.cfg").is_file():
            continue
        for site in list(base.glob("lib/python*/site-packages")) + list(base.glob("Lib/site-packages")):
            try:
                for entry in os.scandir(site):
                    if entry.name.endswith(".dist-info") and len(packages) < MAX_LISTED_PACKAGES:
                        name, _, version = entry.name[:-10].partition("-")
                        packages[f"{name.lower()} ({venv})"] = version
            except OSError:
                continue
    return packages


def _node_modules(root: Path) -> dict[str, str]:
    packages: dict[str, str] = {}
    base = root / "node_modules"
    if not base.is_dir():
        return packages
    try:
        entries = list(os.scandir(base))
    except OSError:
        return packages
    for entry in entries:
        if entry.name.startswith(".") or len(packages) >= MAX_LISTED_PACKAGES:
            continue
        folders = [entry.path]
        if entry.name.startswith("@"):
            try:
                folders = [e.path for e in os.scandir(entry.path)]
            except OSError:
                continue
        for folder in folders:
            manifest = Path(folder) / "package.json"
            try:
                version = json.loads(manifest.read_text(encoding="utf-8")).get("version", "?")
            except (OSError, ValueError):
                version = "?"
            packages[f"{Path(folder).relative_to(base).as_posix()} (node_modules)"] = str(version)
    return packages


def dependency_snapshot(root: Path | None) -> dict[str, Any]:
    """Cheap snapshot: hashes of the manifests/lockfiles at the top of the project + installed package lists."""
    if root is None or not Path(root).is_dir():
        return {}
    root = Path(root)
    manifests = {}
    for name in MANIFESTS:
        digest = _hash(root / name)
        if digest:
            manifests[name] = digest
    for path in list(root.glob("*.csproj"))[:20] + list(root.glob("requirements/*.txt"))[:20]:
        digest = _hash(path)
        if digest:
            manifests[path.relative_to(root).as_posix()] = digest
    return {"manifests": manifests, "packages": {**_site_packages(root), **_node_modules(root)}}


def dependency_changes(before: dict[str, Any], after: dict[str, Any], limit: int = 30) -> list[str]:
    """Readable differences between two snapshots (e.g. "package.json changed", "+ requests 2.32.3 (.venv)")."""
    if not before and not after:
        return []
    lines: list[str] = []
    old_m, new_m = before.get("manifests", {}), after.get("manifests", {})
    for name in sorted(set(old_m) | set(new_m)):
        if name not in old_m:
            lines.append(f"{name} created")
        elif name not in new_m:
            lines.append(f"{name} deleted")
        elif old_m[name] != new_m[name]:
            lines.append(f"{name} changed")
    old_p, new_p = before.get("packages", {}), after.get("packages", {})
    for name in sorted(set(old_p) | set(new_p)):
        if name not in old_p:
            lines.append(f"+ {name.replace(' (', ' ' + new_p[name] + ' (', 1)}")
        elif name not in new_p:
            lines.append(f"- {name}")
        elif old_p[name] != new_p[name]:
            lines.append(f"~ {name}: {old_p[name]} -> {new_p[name]}")
    if len(lines) > limit:
        lines = lines[:limit] + [f"... and {len(lines) - limit} more"]
    return lines
