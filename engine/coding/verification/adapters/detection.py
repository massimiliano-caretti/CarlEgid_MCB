"""
Framework detection of the build/test adapters (build_adapters.py): JS workspaces, Deno / Bun, Bazel
and the late ecosystems (maven, gradle, dotnet, swift, dart, mix, phpunit, rspec, minitest, julia, ctest,
make, container), plus build-tool helpers (maven modules, gradle subprojects, cmake build dir).
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.verification.adapters.common import (
    Detection,
    _first_existing,
    _js_package,
    _make_target,
    _read,
    _wrapper_ready,
    scan_files,
    tool_output,
    wrapper_script,
)
from engine.coding.verification.adapters.discovery import (
    _local_or_path,
    js_package_manager,
    js_workspace_packages,
    js_workspace_patterns,
)

if TYPE_CHECKING:
    from engine.coding.verification.frameworks import Framework


def detect_jsworkspace(root: Path, detection: Detection) -> "Framework | None":
    from engine.coding.verification.frameworks import Framework
    if not js_workspace_patterns(root):
        return None
    packages = {d: info for d, info in js_workspace_packages(root).items()
                if info["test"] and "no test specified" not in info["test"]}
    if not packages:
        return None
    root_script = str((_js_package(root).get("scripts") or {}).get("test", ""))
    delegates = re.search(r"\b(turbo|nx|lerna)\b|\s-r\b|--recursive|--workspaces|\bworkspaces\b|--filter|\s-ws?\b",
                          root_script)
    if root_script and not delegates and "no test specified" not in root_script:
        return None                                      # the root test script tests everything itself (jest projects...)
    manager = js_package_manager(root)
    runner = ""
    if (root / "turbo.json").is_file() and _local_or_path(root, "turbo"):
        runner = "turbo"
    elif (root / "nx.json").is_file() and _local_or_path(root, "nx"):
        runner = "nx"
    if not runner and not shutil.which(manager if manager != "bun" else "bun"):
        detection.missing.append(f"JavaScript workspace ({manager}): {manager} is not installed")
        return None
    return Framework("jsworkspace", root, tool=runner or manager, package_manager=manager,
                     packages={d: info["name"] for d, info in packages.items()},
                     extra={"deps": {d: info["deps"] for d, info in packages.items()}})


def detect_adapter_js(root: Path, detection: Detection) -> "Framework | None":
    """JS-family adapters that take precedence over the generic package.json handling (deno, bun, workspaces)."""
    from engine.coding.verification.frameworks import Framework
    if (root / "deno.json").is_file() or (root / "deno.jsonc").is_file() or (
            (root / "deno.lock").is_file() and not (root / "package.json").is_file()):
        if shutil.which("deno"):
            return Framework("deno", root, tool=shutil.which("deno"))
        detection.missing.append("Deno project (deno.json): deno is not installed")
    if (root / "bun.lockb").is_file() or (root / "bun.lock").is_file() or (root / "bunfig.toml").is_file():
        if shutil.which("bun"):
            script = str((_js_package(root).get("scripts") or {}).get("test", ""))
            if not script or "bun test" in script or "no test specified" in script:
                return Framework("bun", root, tool=shutil.which("bun"))
        else:
            detection.missing.append("Bun project (bun.lock): bun is not installed (falling back to npm when possible)")
    return detect_jsworkspace(root, detection)


def detect_bazel(root: Path, detection: Detection) -> "Framework | None":
    from engine.coding.verification.frameworks import Framework
    if not any((root / name).is_file() for name in ("MODULE.bazel", "WORKSPACE", "WORKSPACE.bazel")):
        return None
    tool = shutil.which("bazel") or shutil.which("bazelisk")
    if tool:
        return Framework("bazel", root, tool=tool)
    detection.missing.append("Bazel workspace (MODULE.bazel / WORKSPACE): neither bazel nor bazelisk is installed")
    return None


def _has_test_sdk(text: str) -> bool:
    return bool(re.search(r"Microsoft\.NET\.Test\.Sdk|<IsTestProject>\s*true|xunit|NUnit|MSTest", text, re.IGNORECASE))


def dotnet_test_projects(root: Path) -> list[str]:
    projects = scan_files(root, lambda r: r.endswith((".csproj", ".fsproj", ".vbproj")), 200)
    return [p for p in projects if _has_test_sdk(_read(root / p, 100_000))]


def detect_late(root: Path, detection: Detection) -> "Framework | None":
    """Adapters tried after the Python / JS / Go / Rust ones (order: JVM, .NET, Swift, Dart, Elixir, PHP, Ruby, C/C++)."""
    from engine.coding.verification.frameworks import Framework
    home = Path.home()
    if (root / "pom.xml").is_file():
        tool = (str(wrapper_script(root, "mvnw")) if _wrapper_ready(root, "mvnw", home / ".m2" / "wrapper" / "dists")
                else "") \
            or shutil.which("mvn") or ""
        if tool:
            return Framework("maven", root, tool=tool, extra={"modules": maven_modules(root)})
        detection.missing.append("Maven project (pom.xml): mvn is not installed (./mvnw would download Maven)")
    if _first_existing(root, ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")):
        tool = (str(wrapper_script(root, "gradlew")) if _wrapper_ready(root, "gradlew", home / ".gradle" / "wrapper" / "dists")
                else "") \
            or shutil.which("gradle") or ""
        if tool:
            return Framework("gradle", root, tool=tool, extra={"subprojects": gradle_subprojects(root)})
        detection.missing.append("Gradle project (build.gradle): gradle is not installed (./gradlew would download it)")
    dotnet_markers = ("*.sln", "*.slnx", "*.csproj", "*.fsproj", "*/*.csproj", "*/*.fsproj", "*/*/*.csproj")
    projects = dotnet_test_projects(root) if any(next(root.glob(m), None) for m in dotnet_markers) else []
    if projects:
        if shutil.which("dotnet"):
            return Framework("dotnet", root, tool=shutil.which("dotnet"), extra={"projects": projects})
        detection.missing.append(".NET test project (*.csproj with a test SDK): dotnet is not installed")
    if (root / "Package.swift").is_file():
        if shutil.which("swift"):
            return Framework("swift", root, tool=shutil.which("swift"))
        detection.missing.append("Swift package (Package.swift): swift is not installed")
    if (root / "pubspec.yaml").is_file():
        flutter = bool(re.search(r"^\s*sdk:\s*flutter\b", _read(root / "pubspec.yaml"), re.MULTILINE))
        tool = shutil.which("flutter") if flutter else shutil.which("dart")
        if tool:
            return Framework("flutter" if flutter else "dart", root, tool=tool)
        detection.missing.append(f"{'Flutter' if flutter else 'Dart'} project (pubspec.yaml): "
                                 f"{'flutter' if flutter else 'dart'} is not installed")
    if (root / "mix.exs").is_file():
        if shutil.which("mix"):
            return Framework("mix", root, tool=shutil.which("mix"))
        detection.missing.append("Elixir project (mix.exs): mix (Elixir) is not installed")
    phpunit_config = _first_existing(root, ("phpunit.xml", "phpunit.xml.dist", "phpunit.dist.xml"))
    if phpunit_config or ((root / "composer.json").is_file() and scan_files(root, lambda r: r.endswith("Test.php"), 1)):
        local = root / "vendor" / "bin" / "phpunit"
        if local.is_file() and shutil.which("php"):
            return Framework("phpunit", root, tool=str(local))
        if shutil.which("phpunit"):
            return Framework("phpunit", root, tool=shutil.which("phpunit"))
        detection.missing.append("PHP project with PHPUnit tests: " + ("php is not installed" if local.is_file()
                                 else "phpunit is not installed (composer install would add vendor/bin/phpunit)"))
    if (root / ".rspec").is_file() or ((root / "spec").is_dir() and scan_files(root, lambda r: r.endswith("_spec.rb"), 1)):
        local = root / "bin" / "rspec"
        tool = str(local) if local.is_file() and shutil.which("ruby") else ""
        if not tool and (root / "Gemfile").is_file() and shutil.which("bundle"):
            tool = "bundle exec rspec"
        tool = tool or shutil.which("rspec") or ""
        if tool:
            return Framework("rspec", root, tool=tool)
        detection.missing.append("Ruby project with RSpec specs: rspec (or bundler) is not installed")
    if ((root / "Rakefile").is_file() or (root / "Gemfile").is_file()) and scan_files(
            root, lambda r: r.endswith(".rb") and (r.endswith("_test.rb") or Path(r).name.startswith("test_")), 1):
        if (root / "Rakefile").is_file() and shutil.which("rake"):
            return Framework("minitest", root, tool="bundle exec rake" if (root / "Gemfile").is_file() and shutil.which("bundle")
                             else shutil.which("rake"))
        if (root / "Rakefile").is_file():
            detection.missing.append("Ruby project with minitest tests: rake is not installed")
    julia_project = root / "Project.toml" if (root / "Project.toml").is_file() else root / "JuliaProject.toml"
    if julia_project.is_file() and (root / "test" / "runtests.jl").is_file():
        from engine.domains.computing.julia.project import project_facts
        from engine.domains.computing.julia.runtime import find_julia
        julia = find_julia()
        if julia:
            return Framework("julia", root, tool=julia, extra={"package": project_facts(root).is_package})
        detection.missing.append("Julia project with tests (test/runtests.jl): julia is not installed")
    cmake = root / "CMakeLists.txt"
    if cmake.is_file() and re.search(r"\b(enable_testing|add_test|ctest|gtest_discover_tests|catch_discover_tests)\s*\(",
                                     _read(cmake) + "".join(_read(p, 50_000) for p in list(root.glob("*/CMakeLists.txt"))[:20]),
                                     re.IGNORECASE):
        if shutil.which("cmake") and shutil.which("ctest"):
            return Framework("ctest", root, tool=shutil.which("ctest"), extra={"build_dir": cmake_build_dir(root)})
        detection.missing.append("CMake project with tests: cmake/ctest is not installed")
    make = _make_target(root)
    if make:
        if shutil.which("make"):
            return Framework("make", root, tool=shutil.which("make"), command=f"make {make[1]}")
        detection.missing.append(f"Makefile with a '{make[1]}' target: make is not installed")
    return None


def python_notes(root: Path) -> list[str]:
    notes = []
    runners = [name for name, present in (("tox", (root / "tox.ini").is_file() or "[tool.tox" in _read(root / "pyproject.toml")),
                                          ("nox", (root / "noxfile.py").is_file())) if present]
    if runners:
        notes.append(f"The project also defines {' and '.join(runners)} sessions: CarlEgid runs pytest directly in the "
                     f"project environment ({' / '.join(runners)} would create new environments, so it is never started "
                     f"automatically).")
    return notes


# --------------------------------------------------------------------------- #
# Build-tool helpers
# --------------------------------------------------------------------------- #

def maven_modules(root: Path) -> list[str]:
    modules = re.findall(r"<module>\s*([^<]+?)\s*</module>", _read(root / "pom.xml"))
    return [m for m in modules if (root / m / "pom.xml").is_file()]


def gradle_subprojects(root: Path) -> list[str]:
    settings = _read(root / "settings.gradle") + _read(root / "settings.gradle.kts")
    names = []
    for include in re.findall(r"include\s*\(?([^\n)]+)\)?", settings):
        names += re.findall(r"""['"]:?([\w\-:.]+)['"]""", include)
    return [n.replace(":", "/") for n in names if (root / n.replace(":", "/")).is_dir()]


def cmake_build_dir(root: Path) -> str:
    """An existing configured build tree of the project ("" = none: a private one is used)."""
    candidates = [root / "build", *sorted(root.glob("cmake-build-*")), *sorted(root.glob("out/build/*")),
                  *sorted(root.glob("build/*"))]
    for candidate in candidates:
        if (candidate / "CMakeCache.txt").is_file():
            return candidate.relative_to(root).as_posix()
    return ""


def ctest_supports_junit(ctest: str) -> bool:
    match = re.search(r"version (\d+)\.(\d+)", tool_output([ctest, "--version"]))
    return bool(match) and (int(match.group(1)), int(match.group(2))) >= (3, 21)
