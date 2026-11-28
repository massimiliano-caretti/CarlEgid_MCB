"""
Test files, categories and impact selection of the build/test adapters (build_adapters.py): which
files are tests, which tests a change selects, unit / integration / e2e and filter_slow_tests.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.verification.adapters.common import (
    E2E,
    E2E_DIRS,
    E2E_NAME,
    INTEGRATION,
    INTEGRATION_DIRS,
    INTEGRATION_NAME,
    JS_SUFFIXES,
    PACKAGE_FRAMEWORKS,
    PYTEST_SLOW_MARK,
    UNIT,
    _json,
    _read,
    scan_files,
)
from engine.coding.verification.adapters.discovery import js_workspace_packages, package_of

if TYPE_CHECKING:
    from engine.coding.verification.frameworks import Framework


# --------------------------------------------------------------------------- #
# Test files, categories and impact selection
# --------------------------------------------------------------------------- #

def is_adapter_test_file(framework: str, relative: str) -> bool:
    path = Path(relative)
    name, suffix, parts = path.name, path.suffix, path.parts[:-1]
    if framework in ("maven", "gradle"):
        return suffix in (".java", ".kt", ".groovy", ".scala") and bool(
            re.search(r"(^Test\w*|\w*(Test|Tests|IT|Spec|TestCase))\.\w+$", name)) and "src" in parts and "main" not in parts
    if framework == "dotnet":
        return suffix in (".cs", ".fs", ".vb") and (bool(re.search(r"Tests?\.\w+$", name))
                                                    or any(re.search(r"tests?$", p, re.IGNORECASE) for p in parts))
    if framework == "phpunit":
        return name.endswith("Test.php")
    if framework == "rspec":
        return name.endswith("_spec.rb")
    if framework == "minitest":
        return suffix == ".rb" and (name.endswith("_test.rb") or name.startswith("test_"))
    if framework == "mix":
        return name.endswith("_test.exs")
    if framework == "julia":
        return suffix == ".jl" and "test" in parts
    if framework == "swift":
        return suffix == ".swift" and "Tests" in parts
    if framework in ("dart", "flutter"):
        return name.endswith("_test.dart")
    if framework == "deno":
        return suffix in JS_SUFFIXES and bool(re.search(r"(^|[._])test\.[cm]?[jt]sx?$", name))
    if framework in ("bun", "jsworkspace"):
        return bool(re.search(r"[._](test|spec)\.[cm]?[jt]sx?$", name)) or ("__tests__" in parts and suffix in JS_SUFFIXES)
    if framework == "bazel":
        return bool(re.search(r"(_test|Test|_spec)\.\w+$", name))
    if framework == "ctest":
        return suffix in (".c", ".cc", ".cpp", ".cxx") and bool(re.search(r"(^test|_test|Test)", path.stem))
    return False


def adapter_count_test_files(root: Path, framework: str) -> int:
    return len(scan_files(root, lambda r: is_adapter_test_file(framework, r), 5000)) or 1


SOURCE_SUFFIXES = {".java", ".kt", ".groovy", ".scala", ".cs", ".fs", ".vb", ".php", ".rb", ".ex", ".exs", ".swift",
                   ".dart", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", *JS_SUFFIXES}
FULL_SUITE_NAMES = {"pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "gradle.properties",
                    "Directory.Build.props", "Directory.Packages.props", "global.json", "Package.swift", "Package.resolved",
                    "pubspec.yaml", "pubspec.lock", "mix.exs", "mix.lock", "composer.json", "composer.lock",
                    "phpunit.xml", "phpunit.xml.dist", "Gemfile", "Gemfile.lock", ".rspec", "Rakefile", "CMakeLists.txt",
                    "Makefile", "MODULE.bazel", "WORKSPACE", "WORKSPACE.bazel", ".bazelrc", "deno.json", "deno.jsonc",
                    "deno.lock", "bunfig.toml", "bun.lock", "bun.lockb", "package.json", "pnpm-workspace.yaml",
                    "pnpm-lock.yaml", "yarn.lock", "package-lock.json", "nx.json", "turbo.json", "tsconfig.json"}


def _test_names_for(framework: str, relative: str) -> set[str]:
    stem = Path(relative).stem
    suffix = Path(relative).suffix
    if framework in ("maven", "gradle"):
        return {f"{stem}Test{suffix}", f"{stem}Tests{suffix}", f"Test{stem}{suffix}", f"{stem}IT{suffix}",
                f"{stem}Spec{suffix}"}
    if framework == "dotnet":
        return {f"{stem}Tests{suffix}", f"{stem}Test{suffix}"}
    if framework == "phpunit":
        return {f"{stem}Test.php"}
    if framework == "rspec":
        return {f"{stem}_spec.rb"}
    if framework == "minitest":
        return {f"{stem}_test.rb", f"test_{stem}.rb"}
    if framework == "mix":
        return {f"{stem}_test.exs"}
    if framework == "swift":
        return {f"{stem}Tests.swift", f"{stem}Test.swift"}
    if framework in ("dart", "flutter"):
        return {f"{stem}_test.dart"}
    if framework in ("deno", "bun"):
        return {f"{stem}{s}" for base in (".test", "_test", ".spec") for s in (f"{base}.ts", f"{base}.js", f"{base}.tsx",
                                                                              f"{base}.mts", f"{base}.mjs")}
    if framework == "ctest":
        return {f"test_{stem}{suffix}", f"{stem}_test{suffix}", f"{stem}Test{suffix}"}
    return set()


def _module_of(root: Path, relative: str, marker_names: tuple[str, ...], stop: Path) -> str | None:
    folder = (root / relative).parent
    while True:
        if any((folder / m).is_file() for m in marker_names):
            return folder.relative_to(root).as_posix()
        if folder == stop or stop not in folder.parents:
            return None
        folder = folder.parent


def _dotnet_project_for(root: Path, relative: str, projects: list[str]) -> str | None:
    owner = package_of(relative, [Path(p).parent.as_posix() for p in projects])
    if owner is None:
        return None
    return next((p for p in projects if Path(p).parent.as_posix() == owner), None)


def adapter_selection(root: Path, changed: list[str], framework: "Framework") -> tuple[list[str], list[str], bool, dict[str, str]]:
    """(test files, packages, full suite?, reasons) for the changed files."""
    name = framework.name
    files: dict[str, str] = {}
    packages: dict[str, str] = {}
    full = False
    reasons: dict[str, str] = {}
    if name in ("make", "container", "julia"):
        return [], [], bool(changed), {"*": "the test command cannot select single tests"} if changed else {}
    relevant = [c for c in changed if Path(c).suffix in SOURCE_SUFFIXES or Path(c).name in FULL_SUITE_NAMES
                or Path(c).name.endswith((".csproj", ".fsproj", ".vbproj", ".sln", "BUILD", "BUILD.bazel"))]
    test_files: list[str] | None = None

    if name == "jsworkspace":
        everything = js_workspace_packages(root) or {d: {"name": n, "deps": []} for d, n in framework.packages.items()}
        by_name = {info["name"]: d for d, info in everything.items()}
        reverse: dict[str, set[str]] = {}
        for directory, info in everything.items():
            for dep in info.get("deps", []):
                if dep in by_name:
                    reverse.setdefault(by_name[dep], set()).add(directory)
        for relative in changed:
            owner = package_of(relative, list(everything))
            if owner is None:
                if Path(relative).name in FULL_SUITE_NAMES or Path(relative).suffix in JS_SUFFIXES:
                    full = True
                    reasons["*"] = f"{relative} is outside every workspace package"
                continue
            queue, seen = [owner], set()
            while queue:                                   # the package and the packages depending on it (affected)
                current = queue.pop()
                if current in seen:
                    continue
                seen.add(current)
                if current in framework.packages:
                    packages.setdefault(current, f"package of {relative}" if current == owner else f"depends on {owner}")
                queue += sorted(reverse.get(current, ()))
        return [], sorted(packages), full, {**reasons, **packages}

    for relative in relevant:
        base = Path(relative).name
        if base in FULL_SUITE_NAMES and base not in ("package.json",):
            if name == "maven" and base == "pom.xml" and Path(relative).parent.as_posix() != ".":
                packages[Path(relative).parent.as_posix()] = f"{relative} changed"
                continue
            full = True
            reasons["*"] = f"{relative} changed (build configuration)"
            continue
        if base.endswith((".csproj", ".fsproj", ".vbproj")) and name == "dotnet":
            projects = framework.extra.get("projects") or []
            if relative in projects:
                packages[relative] = "test project changed"
            else:
                full = True
                reasons["*"] = f"{relative} changed (project file)"
            continue
        if is_adapter_test_file(name, relative):
            if (root / relative).exists():
                files[relative] = "changed test file"
            continue
        if test_files is None:
            test_files = scan_files(root, lambda r: is_adapter_test_file(name, r), 5000)
        wanted = _test_names_for(name, relative)
        named = [t for t in test_files if Path(t).name in wanted]
        for test in named:
            files.setdefault(test, f"named after {relative}")
        if named:
            continue
        # no test named after the file: the module / package that contains it
        owner = None
        if name == "maven":
            owner = _module_of(root, relative, ("pom.xml",), root)
        elif name == "gradle":
            owner = _module_of(root, relative, ("build.gradle", "build.gradle.kts"), root)
        elif name == "bazel":
            owner = _module_of(root, relative, ("BUILD", "BUILD.bazel"), root)
            owner = None if owner is None else ("//..." if owner == "." else f"//{owner}/...")
        elif name == "dotnet":
            projects = framework.extra.get("projects") or []
            referencing = [p for p in projects if Path(relative).parts and Path(relative).parts[0] in _read(root / p)]
            if len(referencing) == 1:
                owner = referencing[0]
        if owner and owner != ".":
            packages.setdefault(owner, f"module of {relative}")
        else:
            full = True
            reasons.setdefault("*", f"no test related by name to {relative}")
    reasons.update(files)
    reasons.update(packages)
    if name not in PACKAGE_FRAMEWORKS and packages:
        full = True
    return sorted(files), sorted(packages) if name in PACKAGE_FRAMEWORKS else [], full, reasons


def test_category(root: Path, relative: str, markers: dict[str, str] | None = None) -> str:
    """unit | integration | e2e of a test file (directories, names, pytest markers, jest projects, source sets)."""
    path = Path(relative)
    lowered = [p.lower() for p in path.parts[:-1]]
    for part in lowered:
        if part in E2E_DIRS or part.startswith("e2e"):
            return E2E
    if markers:
        for prefix, category in markers.items():
            if relative.startswith(prefix):
                return category
    for part in lowered:
        if part in INTEGRATION_DIRS or part.startswith(("integrationtest", "integration-test", "integration_test")):
            return INTEGRATION
    if E2E_NAME.search(path.name):
        return E2E
    if INTEGRATION_NAME.search(path.name):
        return INTEGRATION
    if path.suffix == ".py":
        found = PYTEST_SLOW_MARK.search(_read(root / relative, 200_000))
        if found:
            marker = (found.group(1) or found.group(2) or "").lower()
            return E2E if marker in ("e2e", "end_to_end") else INTEGRATION
    return UNIT


def configured_categories(root: Path) -> dict[str, str]:
    """Path prefixes with a declared category: jest/vitest projects (displayName + roots/testMatch), gradle source sets."""
    result: dict[str, str] = {}
    configs = [root / "jest.config.json"] + [root / "package.json"]
    for config in configs:
        data = _json(config)
        projects = (data.get("jest") or {}).get("projects") if config.name == "package.json" else data.get("projects")
        for project in projects or []:
            if not isinstance(project, dict):
                continue
            label = str(project.get("displayName") if not isinstance(project.get("displayName"), dict)
                        else project["displayName"].get("name", "")).lower()
            category = E2E if "e2e" in label else INTEGRATION if "integration" in label else ""
            if not category:
                continue
            for entry in [*(project.get("roots") or []), *(project.get("testMatch") or [])]:
                prefix = re.split(r"[*?\[{]", str(entry).replace("<rootDir>/", "").removeprefix("./"))[0]
                if prefix and not prefix.endswith("/") and (root / prefix).is_dir():
                    prefix += "/"
                if prefix:
                    result[prefix] = category
    for js_config in ("jest.config.js", "jest.config.ts", "jest.config.mjs", "jest.config.cjs", "vitest.workspace.ts",
                      "vitest.config.ts", "vitest.config.js"):
        text = _read(root / js_config, 100_000)
        for match in re.finditer(r"displayName\s*:\s*['\"]([^'\"]+)['\"][^}]*?(?:roots|testMatch|include)\s*:\s*\[\s*['\"]([^'\"]+)",
                                 text, re.DOTALL):
            label = match.group(1).lower()
            category = E2E if "e2e" in label else INTEGRATION if "integration" in label else ""
            prefix = re.split(r"[*?\[{]", match.group(2).replace("<rootDir>/", "").removeprefix("./"))[0]
            if category and prefix:
                result[prefix] = category
    gradle = _read(root / "build.gradle") + _read(root / "build.gradle.kts")
    for source_set in re.findall(r"\b(\w*(?:integration|e2e|functional|acceptance)\w*)\s*[({]", gradle, re.IGNORECASE):
        if (root / "src" / source_set).is_dir():
            result[f"src/{source_set}/"] = E2E if "e2e" in source_set.lower() else INTEGRATION
    return result


def filter_slow_tests(root: Path, files: list[str], changed: list[str], include_slow: bool) -> tuple[list[str], list[str]]:
    """
    (kept, deferred): integration / e2e test files are kept only when include_slow (thorough) or when the change
    touches them (the file itself or a file in the same folder changed).
    """
    if include_slow or not files:
        return list(files), []
    markers = configured_categories(root)
    # a changed support file of a slow suite (conftest, fixtures, helpers in an integration/e2e folder) touches it
    slow_dirs = {Path(c).parent.as_posix() for c in changed if test_category(root, c, markers) != UNIT}
    kept, deferred = [], []
    for relative in files:
        category = test_category(root, relative, markers)
        if category == UNIT or relative in changed or Path(relative).parent.as_posix() in slow_dirs:
            kept.append(relative)
        else:
            deferred.append(relative)
    return kept, deferred
