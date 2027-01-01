"""
Julia projects: is this folder one, and what does the model need to know about it.

is_julia_project(root)   Project.toml / JuliaProject.toml with Julia content (name + uuid, or [deps] / [compat]), or a
                         folder whose code is mostly .jl files (bounded scan; another ecosystem's manifest wins then)
project_facts(root)      name, version, dependencies, [compat] bounds, the Manifest's Julia version, the test layout
                         (test/runtests.jl, test/Project.toml, @testitem), docs/make.jl, the other TOML files
compat_report(root)      CompatHelper-style check: dependencies without a [compat] entry, with a bound proposed from
                         the version the Manifest resolved (computed from the files, never guessed)

Everything is read from files (no Julia process), so it is cheap and safe to call once per chat.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.domains.computing.julia.runtime import STDLIB, project_file, read_toml

MAX_SCANNED_FILES = 3000
# Manifests of other ecosystems: a folder holding one of them and a few .jl scripts is not a Julia project
OTHER_MANIFESTS = ("pyproject.toml", "setup.py", "package.json", "Cargo.toml", "go.mod", "pom.xml", "build.gradle",
                   "build.gradle.kts", "Gemfile", "composer.json", "mix.exs", "pubspec.yaml", "Package.swift",
                   "CMakeLists.txt", "DESCRIPTION")
OTHER_CODE = {".py", ".js", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".hpp", ".cs",
              ".rb", ".php", ".swift", ".scala", ".r", ".R", ".m", ".f90", ".lua", ".dart", ".ex", ".exs"}
TESTITEM = re.compile(r"^\s*@testitem\b", re.MULTILINE)


def _julia_toml(path: Path | None) -> bool:
    if path is None:
        return False
    data = read_toml(path)
    return bool((data.get("name") and data.get("uuid")) or isinstance(data.get("deps"), dict)
                or isinstance(data.get("compat"), dict))


def _count_code(root: Path) -> tuple[int, int]:
    """(.jl files, other code files) in the project (bounded scan, dependencies and caches skipped)."""
    julia = other = scanned = 0
    for directory, folders, files in os.walk(root):
        folders[:] = [f for f in folders if f not in IGNORED_DIRS and not f.startswith(".")]
        for name in files:
            scanned += 1
            if scanned > MAX_SCANNED_FILES:
                return julia, other
            suffix = os.path.splitext(name)[1]
            if suffix == ".jl":
                julia += 1
            elif suffix in OTHER_CODE:
                other += 1
    return julia, other


def is_julia_project(root: Path | str | None) -> bool:
    """True for a Julia project (see the module docstring); False for anything else, or a missing folder."""
    if root is None:
        return False
    root = Path(root)
    if not root.is_dir():
        return False
    if _julia_toml(project_file(root)):
        return True
    if any((root / name).exists() for name in OTHER_MANIFESTS):
        return False
    julia, other = _count_code(root)
    return julia > 0 and julia >= other


@dataclass
class JuliaProjectFacts:
    root: Path
    name: str = ""
    version: str = ""
    is_package: bool = False                                  # name + uuid: a package (Pkg.test works)
    deps: list[str] = field(default_factory=list)
    compat: dict[str, str] = field(default_factory=dict)
    julia_compat: str = ""
    manifest: str = ""                                        # Manifest.toml / Manifest-v1.12.toml ("" = none)
    manifest_julia: str = ""                                  # julia_version recorded in the Manifest
    resolved: dict[str, str] = field(default_factory=dict)    # package -> version resolved in the Manifest
    tests: str = ""                                           # test/runtests.jl ("" = none)
    test_project: bool = False                                # test/Project.toml (test-only environment)
    testitems: bool = False                                   # @testitem blocks (TestItemRunner / ReTestItems)
    docs: str = ""                                            # docs/make.jl (Documenter) ("" = none)
    other_files: list[str] = field(default_factory=list)      # Artifacts.toml, LocalPreferences.toml, ...

    @property
    def missing_compat(self) -> list[str]:
        return [name for name in self.deps if name not in self.compat and name not in STDLIB]


def _manifest_version(path: Path) -> tuple[int, ...]:
    """(1, 12) of Manifest-v1.12.toml: versions compare as numbers (as text "v1.9" would sort after "v1.12")."""
    return tuple(int(part) for part in re.findall(r"\d+", path.stem))


def _manifest(root: Path) -> Path | None:
    candidates = sorted(root.glob("Manifest-v*.toml"), key=_manifest_version, reverse=True) + [
        root / "JuliaManifest.toml", root / "Manifest.toml"]
    return next((path for path in candidates if path.is_file()), None)


def _resolved(manifest: dict) -> dict[str, str]:
    """Package versions of a Manifest (format 2.0: [deps.Name] tables; format 1.0: top-level arrays)."""
    entries = manifest.get("deps") if isinstance(manifest.get("deps"), dict) else manifest
    result = {}
    for name, value in (entries or {}).items():
        items = value if isinstance(value, list) else [value]
        for item in items:
            if isinstance(item, dict) and item.get("version"):
                result[str(name)] = str(item["version"])
                break
    return result


def _has_testitems(root: Path) -> bool:
    scanned = 0
    for folder in (root / "test", root / "src"):
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.jl"):
            scanned += 1
            if scanned > 400:
                return False
            try:
                if TESTITEM.search(path.read_text(encoding="utf-8", errors="replace")[:200_000]):
                    return True
            except OSError:
                continue
    return False


def project_facts(root: Path | str) -> JuliaProjectFacts:
    root = Path(root)
    facts = JuliaProjectFacts(root)
    path = project_file(root)
    data = read_toml(path) if path else {}
    facts.name = str(data.get("name") or "")
    facts.version = str(data.get("version") or "")
    facts.is_package = bool(data.get("name") and data.get("uuid"))
    facts.deps = sorted(str(n) for n in (data.get("deps") or {}) if isinstance(data.get("deps"), dict))
    compat = data.get("compat") if isinstance(data.get("compat"), dict) else {}
    facts.julia_compat = str(compat.get("julia") or "")
    facts.compat = {str(k): str(v) for k, v in compat.items() if k != "julia"}
    manifest_path = _manifest(root)
    if manifest_path is not None:
        manifest = read_toml(manifest_path)
        facts.manifest = manifest_path.name
        facts.manifest_julia = str(manifest.get("julia_version") or "")
        facts.resolved = _resolved(manifest)
    if (root / "test" / "runtests.jl").is_file():
        facts.tests = "test/runtests.jl"
    facts.test_project = (root / "test" / "Project.toml").is_file()
    facts.testitems = _has_testitems(root)
    if (root / "docs" / "make.jl").is_file():
        facts.docs = "docs/make.jl"
    facts.other_files = [name for name in ("Artifacts.toml", "JuliaArtifacts.toml", "LocalPreferences.toml",
                                           "JuliaFormatter.toml", ".JuliaFormatter.toml") if (root / name).is_file()]
    return facts


def proposed_bound(version: str) -> str:
    """The [compat] bound CompatHelper would write for a resolved version: "1.2" for 1.2.3, "0.4" for 0.4.1
    (semver caret: below 1.0 the minor version is breaking), "0.0.3" for 0.0.3."""
    parts = [int(p) for p in re.findall(r"\d+", version)[:3]] + [0, 0, 0]
    major, minor, patch = parts[:3]
    if major > 0:
        return f"{major}.{minor}"
    if minor > 0:
        return f"0.{minor}"
    return f"0.0.{patch}"


def compat_report(root: Path | str) -> str:
    """Dependencies without a [compat] entry, with the bound proposed from the Manifest (computed)."""
    facts = project_facts(root)
    if not facts.deps:
        return "No [deps] in the project file: nothing to bound."
    lines = []
    if not facts.julia_compat:
        lines.append(f'- julia: no bound (add julia = "{facts.manifest_julia.rsplit(".", 1)[0] or "1"}" to [compat])')
    for name in facts.missing_compat:
        resolved = facts.resolved.get(name)
        lines.append(f'- {name}: no bound' + (f' (Manifest resolved {resolved}: add {name} = "{proposed_bound(resolved)}")'
                                              if resolved else " (not in a Manifest: run julia_pkg instantiate first)"))
    if not lines:
        return f"Every dependency of {facts.name or facts.root.name} has a [compat] bound."
    return "Missing [compat] bounds (CompatHelper style):\n" + "\n".join(lines)
