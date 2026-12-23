"""
Shared pieces of the build/test adapters (build_adapters.py): status and framework constants, test
categories, the Detection / ContainerInfo records and small file / tool helpers.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.core import foreign_dirs

if TYPE_CHECKING:
    from engine.coding.verification.frameworks import Framework


PASSED, FAILED, ERROR, SKIPPED = "passed", "failed", "error", "skipped"
MAX_FAILURE_CHARS = 1500
MAX_SCAN_FILES = 20000
PACKAGE_MARK = "__CARLEGID_PACKAGE__"

# Frameworks handled here; the ones with per-test ids and the ones that can run a selection
ADAPTER_FRAMEWORKS = {"bazel", "jsworkspace", "deno", "bun", "maven", "gradle", "dotnet", "swift", "dart", "flutter",
                      "mix", "phpunit", "rspec", "minitest", "ctest", "make", "container", "julia"}
ADAPTER_ID_FRAMEWORKS = {"bazel", "jsworkspace", "deno", "bun", "maven", "gradle", "dotnet", "swift", "dart", "flutter",
                         "phpunit", "rspec", "ctest", "julia"}
ADAPTER_SELECTABLE = {"bazel", "jsworkspace", "deno", "bun", "maven", "gradle", "dotnet", "swift", "dart", "flutter",
                      "mix", "phpunit", "rspec", "minitest", "ctest"}
# Package-like selection items (modules, subprojects, test projects, bazel packages, workspace packages)
PACKAGE_FRAMEWORKS = {"bazel", "jsworkspace", "maven", "gradle", "dotnet"}

UNIT, INTEGRATION, E2E = "unit", "integration", "e2e"
INTEGRATION_DIRS = {"integration", "integration_tests", "integration-tests", "integrationtest", "integrationtests", "it",
                    "functional", "functional_tests", "acceptance", "system", "system_tests"}
E2E_DIRS = {"e2e", "e2e_tests", "e2e-tests", "end2end", "end-to-end", "endtoend", "cypress", "playwright", "ui-tests"}
INTEGRATION_NAME = re.compile(r"(^|[._-])(integration|it|functional)([._-]|$)|IT\.(java|kt|groovy|scala)$|"
                              r"IntegrationTests?\.\w+$|_integration_test\.go$", re.IGNORECASE)
E2E_NAME = re.compile(r"(^|[._-])(e2e|end2end|endtoend)([._-]|$)|\.cy\.[jt]sx?$|E2ETests?\.\w+$")
PYTEST_SLOW_MARK = re.compile(r"@pytest\.mark\.(integration|e2e|end_to_end|slow|system)\b|"
                              r"pytestmark\s*=.*?pytest\.mark\.(integration|e2e|end_to_end|slow|system)\b")
JS_TEST_NAME = re.compile(r"\.(test|spec)\.[cm]?[jt]sx?$")
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

@dataclass
class ContainerInfo:
    source: str                      # where the configuration was read (e.g. "docker-compose.yml service 'test'")
    command: str = ""                # the configured test command, when there is one

    def describe(self) -> str:
        command = f": it configures `{self.command}`" if self.command else ""
        return (f"tests are meant to run in a container ({self.source}{command}). CarlEgid never starts containers "
                f"automatically: run that command yourself if Docker is available, or ask the user.")


@dataclass
class Detection:
    framework: "Framework | None" = None
    missing: list[str] = field(default_factory=list)       # "Maven project (pom.xml): mvn is not installed"
    notes: list[str] = field(default_factory=list)         # tox / nox / poetry hints
    container: ContainerInfo | None = None

    def explain(self) -> str:
        """One paragraph for the model when no framework can run ("" when there is nothing to say)."""
        parts = []
        if self.missing:
            parts.append("Missing tools (nothing is installed automatically): " + "; ".join(self.missing) + ".")
        if self.container and (self.framework is None or self.framework.name == "container"):
            parts.append(self.container.describe()[0].upper() + self.container.describe()[1:])
        parts += self.notes
        return " ".join(parts)


_version_cache: dict[tuple[str, ...], str] = {}


def tool_output(command: list[str], timeout: float = 10.0) -> str:
    """Output of a quick version command (cached; "" when it cannot run)."""
    key = tuple(command)
    if key not in _version_cache:
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                                  env={**os.environ, "NO_COLOR": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
                                       "DOTNET_NOLOGO": "1"})
            _version_cache[key] = (done.stdout or "") + (done.stderr or "")
        except (OSError, subprocess.SubprocessError):
            _version_cache[key] = ""
    return _version_cache[key]


def _read(path: Path, limit: int = 400_000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _json(path: Path) -> dict:
    try:
        data = json.loads(strip_json_comments(_read(path)))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def strip_json_comments(text: str) -> str:
    """JSONC -> JSON (comments and trailing commas removed; strings untouched)."""
    out, index, length = [], 0, len(text)
    while index < length:
        char = text[index]
        if char == '"':
            end = index + 1
            while end < length and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            out.append(text[index:end + 1])
            index = end + 1
        elif text.startswith("//", index):
            newline = text.find("\n", index)
            index = length if newline < 0 else newline
        elif text.startswith("/*", index):
            close = text.find("*/", index + 2)
            index = length if close < 0 else close + 2
        else:
            out.append(char)
            index += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def scan_files(root: Path, predicate: Callable[[str], bool], limit: int = 5000) -> list[str]:
    """Relative paths (posix) of the project files accepted by the predicate (dependency/build folders skipped)."""
    found: list[str] = []
    seen = 0
    for directory, subdirs, files in foreign_dirs.walk(root):
        subdirs[:] = sorted(d for d in subdirs if d not in IGNORED_DIRS and not d.startswith(".")
                            and d not in ("bazel-out", "obj", "bin", "_build", "deps", "vendor", ".build", ".dart_tool")
                            and not d.startswith("bazel-") and not d.startswith("cmake-build"))
        base = Path(directory).relative_to(root)
        for name in sorted(files):
            seen += 1
            relative = (base / name).as_posix()
            if predicate(relative):
                found.append(relative)
                if len(found) >= limit:
                    return found
        if seen > MAX_SCAN_FILES:
            break
    return found


def _first_existing(root: Path, names: tuple[str, ...]) -> Path | None:
    return next((root / name for name in names if (root / name).is_file()), None)


def wrapper_script(root: Path, wrapper: str, windows: bool | None = None) -> Path:
    """The build wrapper of this OS: gradlew / mvnw (shell scripts), gradlew.bat / mvnw.cmd on Windows."""
    if os.name == "nt" if windows is None else windows:
        for suffix in (".bat", ".cmd"):
            candidate = root / f"{wrapper}{suffix}"
            if candidate.is_file():
                return candidate
    return root / wrapper


def _wrapper_ready(root: Path, wrapper: str, cache: Path) -> bool:
    """A build wrapper (gradlew / mvnw) is used only when its distribution is already downloaded (no install)."""
    return wrapper_script(root, wrapper).is_file() and cache.is_dir() and any(cache.iterdir())


def _js_package(root: Path) -> dict:
    return _json(root / "package.json")


def _make_target(root: Path) -> tuple[Path, str] | None:
    makefile = _first_existing(root, ("GNUmakefile", "makefile", "Makefile"))
    if makefile is None:
        return None
    text = _read(makefile)
    for target in ("test", "check"):
        if re.search(rf"^{target}\s*:(?!=)", text, re.MULTILINE):
            return makefile, target
    return None


def _make_recipe(makefile: Path, target: str) -> str:
    lines = _read(makefile).splitlines()
    recipe, inside = [], False
    for line in lines:
        if re.match(rf"^{re.escape(target)}\s*:(?!=)", line):
            inside = True
            continue
        if inside:
            if line.startswith("\t"):
                recipe.append(line.strip())
            elif line.strip() and not line.startswith("#"):
                break
    return "; ".join(recipe)
