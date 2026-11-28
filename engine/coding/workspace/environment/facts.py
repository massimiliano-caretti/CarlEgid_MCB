"""EnvironmentFacts (the facts of a project and their note) and the helpers: reading files, commands, versions."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


MAX_DEPENDENCIES = 12
COMMAND_TIMEOUT_S = 8.0
NOTE_TITLE = "## Project environment (detected on this machine: write code for these versions)"
CACHE_TTL_S = 600.0

PY_MANIFESTS = ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Pipfile", "uv.lock", "poetry.lock")
JS_MANIFESTS = ("package.json",)
WATCHED_FILES = (*PY_MANIFESTS, "Pipfile.lock", "requirements-dev.txt", "package.json", "package-lock.json",
                 "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb", "deno.json", "deno.lock", "go.mod", "go.work",
                 "Cargo.toml", "Cargo.lock", "Gemfile", "Gemfile.lock", "composer.json", "composer.lock", "pom.xml",
                 "build.gradle", "build.gradle.kts", "global.json", "Package.swift", "pubspec.yaml", "pubspec.lock",
                 "mix.exs", "mix.lock", "CMakeLists.txt", ".nvmrc", ".node-version", ".python-version",
                 ".tool-versions", "rust-toolchain", "rust-toolchain.toml", ".venv/pyvenv.cfg")


@dataclass
class EnvironmentFacts:
    root: str
    system: str = ""
    runtimes: dict[str, str] = field(default_factory=dict)          # "Python" -> "3.12.3 (.venv/bin/python)"
    versions: dict[str, tuple[int, ...]] = field(default_factory=dict)   # "python" -> (3, 12, 3)
    managers: list[str] = field(default_factory=list)                # "uv (uv.lock)"
    constraints: dict[str, str] = field(default_factory=dict)        # "python" -> ">=3.10"
    dependencies: dict[str, list[str]] = field(default_factory=dict) # "Python" -> ["fastapi 0.110.0", ...]
    warnings: list[str] = field(default_factory=list)
    tests: str = ""                                                  # test runner / missing tools / container
    go_language: tuple[int, ...] | None = None                       # go.mod go directive
    node_runtime_code: bool = True                                   # JS files run on Node (not only in browsers)

    def note(self) -> str:
        """Compact note for the model ("" when nothing was detected)."""
        if not (self.runtimes or self.managers or self.tests):
            return ""
        lines = [NOTE_TITLE]
        if self.system:
            lines.append(f"- System: {self.system}")
        for language, runtime in self.runtimes.items():
            key = language.lower()
            line = f"- {language} {runtime}"
            constraint = self.constraints.get(key)
            if constraint:
                line += f"; project requires {constraint}"
            lines.append(line)
            packages = self.dependencies.get(language)
            if packages:
                lines.append(f"  key packages: {', '.join(packages)}")
        if self.managers:
            lines.append(f"- Package managers / lockfiles: {', '.join(self.managers)} (use them; do not mix managers)")
        if self.tests:
            lines.append(f"- Tests: {self.tests}")
        for warning in self.warnings:
            lines.append(f"- WARNING: {warning}")
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _read(path: Path, limit: int = 300_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _json(path: Path) -> dict:
    try:
        data = json.loads(_read(path, 5_000_000))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _toml(path: Path) -> dict:
    try:
        import tomllib
        return tomllib.loads(_read(path, 5_000_000))
    except Exception:
        return {}


def _run(command: list[str], timeout: float = COMMAND_TIMEOUT_S, cwd: Path | None = None) -> str:
    if not command or not (Path(command[0]).is_file() or shutil.which(command[0])):
        return ""
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                              env={**os.environ, "NO_COLOR": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"})
    except (OSError, subprocess.SubprocessError):
        return ""
    return ((done.stdout or "") + "\n" + (done.stderr or "")).strip()


def parse_version(text: str) -> tuple[int, ...] | None:
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    if not match:
        match = re.search(r"\b(\d+)\b", text or "")
        return (int(match.group(1)),) if match else None
    return tuple(int(g) for g in match.groups() if g is not None)


def _version_text(version: tuple[int, ...] | None) -> str:
    return ".".join(str(p) for p in version) if version else "?"


def _compare(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    length = max(len(left), len(right))
    a, b = left + (0,) * (length - len(left)), right + (0,) * (length - len(right))
    return (a > b) - (a < b)


def satisfies(installed: tuple[int, ...], spec: str) -> bool | None:
    """Best-effort check of a version constraint (PEP 440 / npm style); None when it cannot be interpreted."""
    spec = (spec or "").strip()
    if not spec or spec in ("*", "latest", "x"):
        return True
    spec = re.sub(r"([<>=!~^]+)\s+", r"\1", spec)
    alternatives = [part.strip() for part in spec.split("||")]
    results = []
    for alternative in alternatives:
        alternative = re.sub(r"^v?([\d.]+)\s+-\s+v?([\d.]+)$", r">=\1 <=\2", alternative)    # npm hyphen range
        clauses = [c for c in re.split(r"[,\s]+(?=[<>=!~^\d])", alternative) if c.strip()]
        verdict: bool | None = True
        for clause in clauses:
            clause = clause.strip()
            match = re.match(r"^(>=|<=|==|!=|~=|>|<|=|\^|~)?\s*v?([\dxX*]+(?:\.[\dxX*]+)*)\s*$", clause)
            if not match:
                verdict = None
                break
            operator, raw = match.group(1) or "", match.group(2)
            parts = [p for p in raw.split(".")]
            wildcard = any(p in ("x", "X", "*") for p in parts)
            numbers = tuple(int(p) for p in parts if p.isdigit())
            if not numbers:
                continue
            if wildcard or (not operator and len(parts) < 3):
                ok = installed[:len(numbers)] == numbers
            elif operator in (">=",):
                ok = _compare(installed, numbers) >= 0
            elif operator == ">":
                ok = _compare(installed, numbers) > 0
            elif operator == "<=":
                ok = _compare(installed, numbers) <= 0
            elif operator == "<":
                ok = _compare(installed, numbers) < 0
            elif operator == "!=":
                ok = installed[:len(numbers)] != numbers
            elif operator == "^":
                first = next((i for i, n in enumerate(numbers) if n != 0), len(numbers) - 1)
                upper = numbers[:first] + (numbers[first] + 1,)
                ok = _compare(installed, numbers) >= 0 and _compare(installed, upper) < 0
            elif operator in ("~", "~="):
                if operator == "~=":                     # PEP 440 compatible release
                    upper = numbers[:-2] + (numbers[-2] + 1,) if len(numbers) >= 2 else (numbers[0] + 1,)
                else:                                    # npm tilde
                    upper = (numbers[0] + 1,) if len(numbers) == 1 else (numbers[0], numbers[1] + 1)
                ok = _compare(installed, numbers) >= 0 and _compare(installed, upper) < 0
            else:                                        # == or = or exact
                ok = installed[:len(numbers)] == numbers
            verdict = verdict and ok
        results.append(verdict)
    if any(r is True for r in results):
        return True
    if all(r is False for r in results):
        return False
    return None


def _relative(path: str, root: Path) -> str:
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return path


def _system() -> str:
    pretty = ""
    for line in _read(Path("/etc/os-release"), 5000).splitlines():
        if line.startswith("PRETTY_NAME="):
            pretty = line.split("=", 1)[1].strip().strip('"')
    machine = platform.machine() or "?"
    name = {"Darwin": "macOS"}.get(platform.system(), platform.system())
    if name == "macOS":
        pretty = platform.mac_ver()[0]
    return f"{name} {machine}" + (f" ({pretty})" if pretty else "")
