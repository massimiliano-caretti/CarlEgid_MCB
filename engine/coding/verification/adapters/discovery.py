"""
Project layout facts for the build/test adapters (build_adapters.py): container test setups
(devcontainer, compose, docker test scripts) and workspaces (JS, Python, Cargo, go.work packages).
"""

from __future__ import annotations

import fnmatch
import logging
import re
import shlex
import shutil
from pathlib import Path

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.coding.verification.adapters.common import (
    ContainerInfo,
    _js_package,
    _json,
    _make_recipe,
    _make_target,
    _read,
)

logger = logging.getLogger(__name__)


DOCKER_COMMAND = re.compile(r"\b(docker(-compose)?|podman(-compose)?)\b|\bdevcontainer\s+exec\b")


def detect_container(root: Path) -> ContainerInfo | None:
    """Reads (never runs) the container test configuration: compose test service, devcontainer, docker test scripts."""
    for name in ("docker-compose.test.yml", "docker-compose.test.yaml", "compose.test.yml", "compose.test.yaml",
                 "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        path = root / name
        if not path.is_file():
            continue
        try:
            import yaml
            data = yaml.safe_load(_read(path)) or {}
        except Exception:
            continue
        services = data.get("services") if isinstance(data, dict) else None
        for service, config in (services.items() if isinstance(services, dict) else ()):
            if "test" in str(service).lower() and isinstance(config, dict):
                command = config.get("command") or config.get("entrypoint") or ""
                if isinstance(command, list):
                    command = shlex.join(str(c) for c in command)
                runner = f"docker compose -f {name} run --rm {service}"
                return ContainerInfo(f"{name} service '{service}'", f"{runner}" + (f"  (runs: {command})" if command else ""))
    package = _js_package(root)
    script = str((package.get("scripts") or {}).get("test", "")) if package else ""
    if script and DOCKER_COMMAND.search(script):
        return ContainerInfo("package.json test script", script)
    make = _make_target(root)
    if make:
        recipe = _make_recipe(*make)
        if DOCKER_COMMAND.search(recipe):
            return ContainerInfo(f"{make[0].name} target '{make[1]}'", recipe)
    for candidate in (root / ".devcontainer" / "devcontainer.json", root / ".devcontainer.json"):
        if candidate.is_file():
            data = _json(candidate)
            build = data.get("build") if isinstance(data.get("build"), dict) else {}
            image = data.get("image") or data.get("dockerComposeFile") or build.get("dockerfile") or ""
            customizations = data.get("customizations") if isinstance(data.get("customizations"), dict) else {}
            custom = customizations.get("carlegid") or {}
            command = str(custom.get("testCommand") or data.get("postAttachCommand") or "") if isinstance(custom, dict) else ""
            return ContainerInfo(f"devcontainer {candidate.relative_to(root).as_posix()}"
                                 + (f", image {image}" if isinstance(image, str) and image else ""), command)
    return None


# ------------------------------- workspaces -------------------------------- #

def _expand_globs(root: Path, patterns: list[str], marker: str) -> list[str]:
    """Package directories (relative) matched by workspace globs that contain the marker file."""
    included: set[str] = set()
    excluded = [p[1:].strip("/") for p in patterns if isinstance(p, str) and p.startswith("!")]
    for pattern in patterns:
        if not isinstance(pattern, str) or pattern.startswith("!"):
            continue
        pattern = pattern.strip().strip("/").removeprefix("./")
        if not pattern:
            continue
        if ".." in Path(pattern).parts or Path(pattern).is_absolute():
            continue                                  # a package outside the project (../shared) is not tested here
        try:
            matches = list(root.glob(pattern)) if any(c in pattern for c in "*?[") else [root / pattern]
        except (ValueError, NotImplementedError):
            continue
        for match in matches[:500]:
            relative = match.relative_to(root)
            if (match / marker).is_file() and not set(relative.parts) & IGNORED_DIRS:
                included.add(relative.as_posix())
    return sorted(d for d in included if not any(fnmatch.fnmatch(d, e) for e in excluded))


def js_workspace_patterns(root: Path) -> list[str]:
    patterns: list[str] = []
    pnpm = root / "pnpm-workspace.yaml"
    if pnpm.is_file():
        try:
            import yaml
            data = yaml.safe_load(_read(pnpm)) or {}
            patterns += [str(p) for p in data.get("packages", []) or []]
        except Exception as exc:
            logger.debug("pnpm-workspace.yaml not read: %s", exc)
    package = _js_package(root)
    workspaces = package.get("workspaces")
    if isinstance(workspaces, dict):
        workspaces = workspaces.get("packages")
    if isinstance(workspaces, list):
        patterns += [str(p) for p in workspaces]
    lerna = _json(root / "lerna.json")
    if isinstance(lerna.get("packages"), list):
        patterns += [str(p) for p in lerna["packages"]]
    if not patterns and ((root / "nx.json").is_file() or (root / "turbo.json").is_file()):
        patterns = ["packages/*", "apps/*", "libs/*"]
    return list(dict.fromkeys(patterns))


def js_workspace_packages(root: Path) -> dict[str, dict]:
    """package dir -> {"name", "test" (script), "deps" (names)} for every workspace package."""
    packages: dict[str, dict] = {}
    for directory in _expand_globs(root, js_workspace_patterns(root), "package.json"):
        data = _json(root / directory / "package.json")
        deps = {name for section in ("dependencies", "devDependencies", "peerDependencies")
                if isinstance(data.get(section), dict) for name in data[section]}
        packages[directory] = {"name": str(data.get("name") or directory), "test": str((data.get("scripts") or {}).get("test", "")),
                               "deps": sorted(deps)}
    return packages


def python_workspace_members(root: Path) -> list[str]:
    """uv workspace members ([tool.uv.workspace] members) with a pyproject.toml."""
    try:
        import tomllib
        data = tomllib.loads(_read(root / "pyproject.toml"))
    except Exception:
        return []
    members = (((data.get("tool") or {}).get("uv") or {}).get("workspace") or {}).get("members") or []
    excluded = (((data.get("tool") or {}).get("uv") or {}).get("workspace") or {}).get("exclude") or []
    return _expand_globs(root, [*members, *[f"!{e}" for e in excluded]], "pyproject.toml")


def cargo_workspace_members(root: Path) -> list[str]:
    try:
        import tomllib
        data = tomllib.loads(_read(root / "Cargo.toml"))
    except Exception:
        return []
    members = (data.get("workspace") or {}).get("members") or []
    return _expand_globs(root, members, "Cargo.toml")


def go_work_modules(root: Path) -> list[str]:
    """Module directories of a go.work file ('use' directives)."""
    text = _read(root / "go.work")
    if not text:
        return []
    found = re.findall(r"^\s*use\s+(\S+)\s*$", text, re.MULTILINE)
    for block in re.findall(r"^\s*use\s*\((.*?)\)", text, re.MULTILINE | re.DOTALL):
        found += [line.split("//")[0].strip() for line in block.splitlines() if line.split("//")[0].strip()]
    return sorted({f.strip('"').removeprefix("./").rstrip("/") or "." for f in found})


def go_module_paths(root: Path, directories: list[str]) -> dict[str, str]:
    """module import path -> directory (relative) for the go.work modules."""
    result = {}
    for directory in directories:
        match = re.search(r"^module\s+(\S+)", _read(root / directory / "go.mod"), re.MULTILINE)
        if match:
            result[match.group(1)] = directory
    return result


def workspace_packages(root: Path) -> dict[str, str]:
    """Monorepo packages of any ecosystem: directory -> kind (js, uv, cargo, go)."""
    result: dict[str, str] = {}
    for directory in js_workspace_packages(root):
        result[directory] = "js"
    for directory in python_workspace_members(root):
        result.setdefault(directory, "uv")
    for directory in cargo_workspace_members(root):
        result.setdefault(directory, "cargo")
    for directory in go_work_modules(root):
        if directory != ".":
            result.setdefault(directory, "go")
    return result


def package_of(relative: str, packages: list[str] | dict) -> str | None:
    """The deepest package directory containing the file (None = outside every package, e.g. root config)."""
    best = None
    for directory in packages:
        if directory in (".", "") or relative == directory or relative.startswith(directory.rstrip("/") + "/"):
            if best is None or len(directory) > len(best):
                best = directory
    return None if best in (".", "") else best


def js_package_manager(root: Path) -> str:
    if (root / "pnpm-lock.yaml").is_file() or (root / "pnpm-workspace.yaml").is_file():
        return "pnpm"
    if (root / "yarn.lock").is_file() or (root / ".yarnrc.yml").is_file():
        return "yarn"
    if (root / "bun.lockb").is_file() or (root / "bun.lock").is_file():
        return "bun"
    manager = str(_js_package(root).get("packageManager") or "")
    for name in ("pnpm", "yarn", "bun", "npm"):
        if manager.startswith(name):
            return name
    return "npm"


def _local_or_path(root: Path, name: str) -> str:
    local = root / "node_modules" / ".bin" / name
    return str(local) if local.exists() else (shutil.which(name) or "")
