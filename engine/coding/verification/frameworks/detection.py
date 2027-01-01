"""Which test framework a project uses, and the configured command."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.coding.strategies.test_projects import (TYPESCRIPT, is_django, is_js_test, nested_python_tests,
                                                    node_reads_typescript, subprojects)
from engine.coding.strategies.test_runner import has_pytest_tests, project_python
from engine.coding.verification import build_adapters as adapters

from engine.coding.verification.frameworks.common import (
    DETECTION_TTL_S,
    Framework,
    _detection_cache,
    IMPORT_RECHECK_S,
    _import_cache,
    logger,
)
from engine.core import foreign_dirs


def python_can_import(python: str, module: str) -> bool:
    """True when the interpreter can import the module (never installs anything)."""
    key = (python, module)
    cached = _import_cache.get(key)
    if cached is not None and (cached[0] or time.monotonic() - cached[1] < IMPORT_RECHECK_S):
        return cached[0]
    if Path(python).resolve() == Path(sys.executable).resolve():
        import importlib
        import importlib.util
        if cached is not None:
            importlib.invalidate_caches()             # the finders' cached folder listings predate the install
        found = importlib.util.find_spec(module) is not None
    else:
        try:
            found = subprocess.run([python, "-c", f"import {module}"], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            found = False
    _import_cache[key] = (found, time.monotonic())
    return found


def _package_json(root: Path) -> dict:
    try:
        return json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _node_bin(root: Path, name: str) -> str:
    candidate = root / "node_modules" / ".bin" / name
    return str(candidate) if candidate.exists() else ""


def js_test_files(root: Path, limit: int = 2000) -> list[str]:
    """Relative paths of the JS/TS test files (dependency / build folders are never entered: node_modules can hold
    hundreds of thousands of files, and detection asks for one file only)."""
    found: list[str] = []
    for directory, subdirs, files in foreign_dirs.walk(root):
        subdirs[:] = sorted(name for name in subdirs if name not in IGNORED_DIRS)
        base = Path(directory).relative_to(root)
        for name in sorted(files):
            if TYPESCRIPT.search(name) and not node_reads_typescript():
                continue
            if is_js_test(root, (base / name).as_posix()):
                found.append((base / name).as_posix())
                if len(found) >= limit:
                    return sorted(found)
    return sorted(found)


def detect_framework(root: Path, default_python: str, configured_command: str = "") -> Framework | None:
    """The framework of the project (None = no tests recognized: detect() says why). A fresh copy: callers may tune it."""
    found = detect(root, default_python, configured_command).framework
    return replace(found) if found is not None else None


def _detection_key(root: Path, default_python: str, configured: str) -> tuple:
    stamps = []
    for name in ("package.json", "pyproject.toml", "pom.xml", "build.gradle", "build.gradle.kts", "CMakeLists.txt",
                 "Makefile", "go.mod", "go.work", "Cargo.toml", "pubspec.yaml", "mix.exs", "Package.swift",
                 "composer.json", "Gemfile", "MODULE.bazel", "WORKSPACE", "deno.json", "pnpm-workspace.yaml"):
        try:
            stamps.append((root / name).stat().st_mtime_ns)
        except OSError:
            stamps.append(0)
    try:
        listing = tuple(sorted(os.listdir(root)))
    except OSError:
        listing = ()
    return str(root), default_python, configured, tuple(stamps), hash(listing), os.environ.get("PATH", "")


def detect(root: Path, default_python: str, configured_command: str = "") -> adapters.Detection:
    """Framework + missing tools + container setup + notes (cached while the project's manifests do not change)."""
    root = Path(root)
    key = _detection_key(root, default_python, configured_command)
    cached = _detection_cache.get(key)
    if cached is None or time.monotonic() - cached[0] > DETECTION_TTL_S:
        if len(_detection_cache) > 64:
            _detection_cache.clear()
        cached = _detection_cache[key] = (time.monotonic(), _detect(root, default_python, configured_command))
    return cached[1]


def _detect(root: Path, default_python: str, configured_command: str) -> adapters.Detection:
    detection = adapters.Detection()
    detection.container = adapters.detect_container(root)
    if configured_command.strip():
        if adapters.DOCKER_COMMAND.search(configured_command):
            detection.container = adapters.ContainerInfo("the configured test command", configured_command.strip())
            return detection
        detection.framework = Framework("command", root, command=configured_command.strip())
        return detection
    found = adapters.detect_bazel(root, detection) or _detect_core(root, default_python, detection)
    if found is None:
        found = adapters.detect_late(root, detection)
    if found is None and not subprojects(root) and not is_django(root) and nested_python_tests(root):
        found = _python_framework(root, default_python)
    if found is not None and found.name in ("npm", "make") and detection.container is not None and \
            adapters.DOCKER_COMMAND.search(detection.container.command or ""):
        found = None                                 # its test command starts containers: reported, never run
    if found is not None and found.name in ("pytest", "unittest"):
        detection.notes += adapters.python_notes(root)
    detection.framework = found
    return detection


def no_framework_reason(root: Path, default_python: str = "", configured_command: str = "") -> str:
    """Why no tests can run (English), for the model and the verification card."""
    detection = detect(root, default_python or sys.executable, configured_command)
    extra = detection.explain()
    return "no test framework recognised in the project" + (f" ({extra})" if extra else "")


def _detect_core(root: Path, default_python: str, detection: adapters.Detection) -> Framework | None:
    """pytest / unittest / node / jest / vitest / npm / go / cargo (+ deno, bun, JS workspaces first)."""
    return (_detect_js_package(root, detection) or _detect_python(root, default_python) or _detect_node(root)
            or _detect_go(root, detection) or _detect_cargo(root, detection))


def detect_language(root: Path, language: str, default_python: str) -> Framework | None:
    """The framework of ONE language in a folder ("python" | "js" | "go" | "rust"): in a project with several, detect()
    names only the first (engine/coding/verification/other_suites.py asks for the others)."""
    detection = adapters.Detection()
    if language == "python":
        return _detect_python(root, default_python)
    if language == "js":
        return _detect_js_package(root, detection) or _detect_node(root)
    if language == "go":
        return _detect_go(root, detection)
    return _detect_cargo(root, detection) if language == "rust" else None


def _detect_js_package(root: Path, detection: adapters.Detection) -> Framework | None:
    special = adapters.detect_adapter_js(root, detection)
    if special is not None:
        return special
    package = _package_json(root)
    if package:
        dependencies = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
        script = str(package.get("scripts", {}).get("test", ""))
        if "vitest" in dependencies or "vitest" in script:
            binary = _node_bin(root, "vitest")
            if binary:
                return Framework("vitest", root, binary=binary)
        if "jest" in dependencies or "jest" in script:
            binary = _node_bin(root, "jest")
            if binary:
                return Framework("jest", root, binary=binary)
        if ("node --test" in script or (not script and js_test_files(root, 1))) and shutil.which("node"):
            return Framework("node", root)
        if script and "no test specified" not in script and shutil.which("npm"):
            return Framework("npm", root, extra={"script": script})
    return None


def _detect_python(root: Path, default_python: str) -> Framework | None:
    return _python_framework(root, default_python) if has_pytest_tests(root) else None


def _python_framework(root: Path, default_python: str) -> Framework:
    python = project_python(root, default_python)
    return Framework("pytest" if python_can_import(python, "pytest") else "unittest", root, python=python)


def _detect_node(root: Path) -> Framework | None:
    return Framework("node", root) if shutil.which("node") and js_test_files(root, 1) else None


def _detect_go(root: Path, detection: adapters.Detection) -> Framework | None:
    if not ((root / "go.mod").exists() or (root / "go.work").exists()):
        return None
    if shutil.which("go"):
        match = re.search(r"^module\s+(\S+)", (root / "go.mod").read_text(errors="replace"), re.MULTILINE) \
            if (root / "go.mod").exists() else None
        modules = adapters.go_work_modules(root) if (root / "go.work").exists() else []
        return Framework("go", root, go_module=match.group(1) if match else "",
                         extra={"go_modules": adapters.go_module_paths(root, modules)} if modules else {})
    detection.missing.append("Go module (go.mod): go is not installed")
    return None


def _detect_cargo(root: Path, detection: adapters.Detection) -> Framework | None:
    if not (root / "Cargo.toml").exists():
        return None
    if shutil.which("cargo"):
        return Framework("cargo", root)
    detection.missing.append("Rust crate (Cargo.toml): cargo is not installed")
    return None


def configured_command(root: Path, setting: str = "") -> str:
    """Generic test command: CarlEgid.md front matter (verification: {command: ...} or test_command:), else the setting."""
    try:
        from engine.coding.workspace.project_hooks import HOOKS_FILE, _front_matter
        notes = root / HOOKS_FILE
        if notes.is_file():
            front = _front_matter(notes.read_text(encoding="utf-8", errors="replace")[:20000])
            section = front.get("verification")
            if isinstance(section, dict) and section.get("command"):
                return str(section["command"])
            if front.get("test_command"):
                return str(front["test_command"])
    except Exception as exc:
        logger.warning("Test command in CarlEgid.md not read, using the setting: %s", exc)
    return setting or ""


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def python_env(root: Path) -> dict[str, str]:
    paths = [str(root)] + ([str(root / "src")] if (root / "src").is_dir() else [])
    return {"PYTHONPATH": os.pathsep.join(paths), "PYTHONDONTWRITEBYTECODE": "1"}
