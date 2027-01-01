"""
Dependencies: manifests / lockfiles of every ecosystem, new packages of the turn, all project dependencies.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable

import tomllib

from engine.coding.verification.security.common import _read

# --------------------------------------------------------------------------- #
# Dependencies: manifests, new packages, audit tools
# --------------------------------------------------------------------------- #

PYPI, NPM, CARGO, GO, GEM, NUGET = "pypi", "npm", "cargo", "golang", "gem", "nuget"
LOCKFILES = {"package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
             "uv.lock", "Cargo.lock", "go.sum", "Gemfile.lock", "packages.lock.json"}
MANIFESTS = {"requirements.txt", "pyproject.toml", "Pipfile", "setup.cfg", "setup.py", "package.json", "Cargo.toml",
             "go.mod", "Gemfile", "packages.config", "Directory.Packages.props"}
REQUIREMENT_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?:(===?|~=|>=|<=|!=|>|<)\s*([^\s;,#]+))?")


def is_manifest(relative: str) -> bool:
    name = Path(relative).name
    return (name in MANIFESTS or name in LOCKFILES or name.endswith((".csproj", ".fsproj", ".vbproj"))
            or bool(re.fullmatch(r"requirements[\w.-]*\.(txt|in)", name)))


def normalize_name(ecosystem: str, name: str) -> str:
    name = name.strip()
    if ecosystem == PYPI:
        return re.sub(r"[-_.]+", "-", name).lower()
    return name.lower() if ecosystem in (NUGET, GEM) else name


def _requirements(text: str) -> dict[str, str]:
    found = {}
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith(("#", "-", "git+", "http:", "https:", ".", "/")):
            continue
        match = REQUIREMENT_LINE.match(line)
        if match:
            found[match.group(1)] = match.group(3) or ""
    return found


def _pep508(items: Iterable) -> dict[str, str]:
    return _requirements("\n".join(str(item) for item in items))


def parse_dependencies(relative: str, text: str) -> dict[tuple[str, str], str]:
    """(ecosystem, normalized name) -> version (or the version spec) of one manifest / lockfile."""
    name = Path(relative).name
    raw: dict[str, str] = {}
    ecosystem = ""
    try:
        if re.fullmatch(r"requirements[\w.-]*\.(txt|in)", name):
            ecosystem, raw = PYPI, _requirements(text)
        elif name == "pyproject.toml":
            data = tomllib.loads(text)
            ecosystem = PYPI
            project = data.get("project") or {}
            raw = _pep508(project.get("dependencies") or [])
            for group in (project.get("optional-dependencies") or {}).values():
                raw.update(_pep508(group))
            poetry = (data.get("tool") or {}).get("poetry") or {}
            for section in ("dependencies", "dev-dependencies"):
                for key, value in (poetry.get(section) or {}).items():
                    if key.lower() != "python":
                        raw[key] = value if isinstance(value, str) else str((value or {}).get("version", ""))
        elif name == "Pipfile":
            data = tomllib.loads(text)
            ecosystem = PYPI
            for section in ("packages", "dev-packages"):
                for key, value in (data.get(section) or {}).items():
                    raw[key] = value if isinstance(value, str) else str((value or {}).get("version", ""))
        elif name == "Pipfile.lock":
            data = json.loads(text)
            ecosystem = PYPI
            for section in ("default", "develop"):
                for key, value in (data.get(section) or {}).items():
                    raw[key] = str((value or {}).get("version", "")).lstrip("=")
        elif name in ("poetry.lock", "uv.lock", "Cargo.lock"):
            data = tomllib.loads(text)
            ecosystem = CARGO if name == "Cargo.lock" else PYPI
            raw = {str(p.get("name")): str(p.get("version", "")) for p in data.get("package") or [] if p.get("name")}
        elif name == "Cargo.toml":
            data = tomllib.loads(text)
            ecosystem = CARGO
            for section in ("dependencies", "dev-dependencies", "build-dependencies"):
                for key, value in (data.get(section) or {}).items():
                    raw[key] = value if isinstance(value, str) else str((value or {}).get("version", ""))
        elif name == "package.json":
            data = json.loads(text)
            ecosystem = NPM
            for section in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
                raw.update({k: str(v) for k, v in (data.get(section) or {}).items()})
        elif name in ("package-lock.json", "npm-shrinkwrap.json"):
            data = json.loads(text)
            ecosystem = NPM
            for key, value in (data.get("packages") or {}).items():
                if key and "node_modules/" in key:
                    raw[key.rsplit("node_modules/", 1)[1]] = str((value or {}).get("version", ""))
            for key, value in (data.get("dependencies") or {}).items():
                raw.setdefault(key, str((value or {}).get("version", "")))
        elif name == "yarn.lock":
            ecosystem = NPM
            current: list[str] = []
            for line in text.splitlines():
                if line and not line.startswith((" ", "#")) and line.rstrip().endswith(":"):
                    current = [re.sub(r"^\"|\"$", "", spec.strip()).rsplit("@", 1)[0] for spec in line.rstrip(":").split(",")]
                elif current and line.strip().startswith("version"):
                    version = line.split(None, 1)[1].strip().strip('"') if len(line.split(None, 1)) > 1 else ""
                    raw.update({package: version for package in current if package})
                    current = []
        elif name == "pnpm-lock.yaml":
            ecosystem = NPM
            for match in re.finditer(r"^\s{2}['\"]?/?((?:@[^/\s]+/)?[^@\s/'\"]+)@([^:(\s'\"]+)", text, re.MULTILINE):
                raw[match.group(1)] = match.group(2)
        elif name == "go.mod":
            ecosystem = GO
            for match in re.finditer(r"^\s*(?:require\s+)?([\w.-]+\.[\w./-]+)\s+(v[\w.+-]+)", text, re.MULTILINE):
                raw[match.group(1)] = match.group(2)
        elif name == "Gemfile.lock":
            ecosystem = GEM
            for match in re.finditer(r"^ {4}([A-Za-z0-9_.-]+) \(([^)]+)\)$", text, re.MULTILINE):
                raw[match.group(1)] = match.group(2)
        elif name == "Gemfile":
            ecosystem = GEM
            for match in re.finditer(r"^\s*gem\s+['\"]([^'\"]+)['\"](?:\s*,\s*['\"]([^'\"]+)['\"])?", text, re.MULTILINE):
                raw[match.group(1)] = match.group(2) or ""
        elif name.endswith((".csproj", ".fsproj", ".vbproj", ".props")) or name == "packages.config":
            ecosystem = NUGET
            for match in re.finditer(r"<Package(?:Reference|Version)\s+Include=\"([^\"]+)\"(?:\s+Version=\"([^\"]*)\")?", text):
                raw[match.group(1)] = match.group(2) or ""
            for match in re.finditer(r"<package\s+id=\"([^\"]+)\"\s+version=\"([^\"]*)\"", text):
                raw[match.group(1)] = match.group(2)
    except (ValueError, tomllib.TOMLDecodeError, AttributeError, TypeError):
        return {}
    return {(ecosystem, normalize_name(ecosystem, key)): str(value) for key, value in raw.items() if key}


def new_dependencies(changes: dict[str, str | None], root: Path) -> dict[tuple[str, str], str]:
    """Dependencies added or whose version changed in the turn's manifests / lockfiles."""
    result: dict[tuple[str, str], str] = {}
    for relative, original in changes.items():
        if not is_manifest(relative):
            continue
        path = Path(root) / relative
        current = _read(path)
        if current is None:
            continue
        before = parse_dependencies(relative, original) if original else {}
        for key, version in parse_dependencies(relative, current).items():
            if before.get(key) != version and key not in result:
                result[key] = version
    return result


def project_dependencies(root: Path) -> dict[tuple[str, str], str]:
    """All the declared / locked dependencies of the project (lockfiles win over manifests)."""
    root = Path(root)
    found: dict[tuple[str, str], str] = {}
    candidates = sorted(p for p in root.iterdir() if p.is_file() and is_manifest(p.name)) if root.is_dir() else []
    for path in sorted(candidates, key=lambda p: p.name in LOCKFILES):          # lockfiles last: exact versions
        text = _read(path)
        if text is not None:
            for key, version in parse_dependencies(path.name, text).items():
                if version or key not in found:
                    found[key] = version
    return found
