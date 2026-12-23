"""
Which programming language a project is in: the shared detection of the language packs (one pack per project).

census(root) counts the project's source files by language with a bounded walk (dependency, build and cache folders
skipped, minified / generated files ignored) and lists the manifests at its root. primary_language(root) decides:

  1. the languages with a manifest at the root (package.json, pom.xml, Cargo.toml, pyproject.toml...) are the
     candidates; the one with the most source files wins (a Python project with a package.json for its front end is
     still Python when most of its code is Python);
  2. no manifest: the language with the most source files;
  3. a tie: the order of LANGUAGES (the more specific ecosystem first).

Python and Julia are counted too, so a pack never claims a Python or Julia project: those have their own packs. The
result is cached briefly per root (several packs ask about the same project in one decision).
"""

from __future__ import annotations

import os
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from engine.core import foreign_dirs

MAX_FILES = 6000                     # files looked at, at most (a huge tree is sampled, not walked whole)
MAX_DEPTH = 7
CACHE_TTL_S = 30.0

# Language key -> source file extensions (lower case). The web languages count for "javascript" (one pack: JS / TS
# and the HTML / CSS around them); database files and SQL scripts for "sql".
LANGUAGES: dict[str, tuple[str, ...]] = {
    "python": (".py", ".pyi", ".ipynb"),
    "julia": (".jl",),
    "javascript": (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte", ".astro",
                   ".html", ".htm", ".css", ".scss", ".sass", ".less"),
    "jvm": (".java", ".kt", ".kts", ".scala", ".groovy"),
    "dotnet": (".cs", ".fs", ".vb", ".razor", ".cshtml"),
    "go": (".go",),
    "rust": (".rs",),
    "cfamily": (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".ipp", ".cu"),
    "php": (".php", ".phtml"),
    "ruby": (".rb", ".rake", ".erb", ".gemspec"),
    "dart": (".dart",),
    "r": (".r", ".rmd", ".qmd", ".rd"),
    "sql": (".sql", ".prisma", ".db", ".sqlite", ".sqlite3", ".duckdb", ".ddb"),
    "shell": (".sh", ".bash", ".zsh", ".ksh", ".ps1", ".psm1", ".psd1", ".bat", ".cmd"),
}
# Manifests at the root of a project in each language (exact names, or "*.ext" patterns)
MANIFESTS: dict[str, tuple[str, ...]] = {
    "python": ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "environment.yml"),
    "julia": ("Project.toml", "JuliaProject.toml"),
    "javascript": ("package.json", "deno.json", "deno.jsonc", "tsconfig.json", "bun.lockb", "bun.lock"),
    "jvm": ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "build.sbt"),
    "dotnet": ("*.sln", "*.csproj", "*.fsproj", "*.vbproj", "global.json", "Directory.Build.props"),
    "go": ("go.mod", "go.work"),
    "rust": ("Cargo.toml",),
    "cfamily": ("CMakeLists.txt", "meson.build", "configure.ac", "conanfile.txt", "conanfile.py", "vcpkg.json"),
    "php": ("composer.json",),
    "ruby": ("Gemfile", "*.gemspec", "Rakefile"),
    "dart": ("pubspec.yaml",),
    "r": ("DESCRIPTION", "renv.lock", "*.Rproj"),
    "sql": ("dbt_project.yml", ".sqlfluff", "flyway.conf", "flyway.toml", "liquibase.properties", "sqitch.plan"),
    "shell": (),
}
SKIPPED_DIRS = {"node_modules", ".git", ".hg", ".svn", ".venv", "venv", "env", "__pycache__", "dist", "build", "out",
                "target", "vendor", "obj", ".next", ".nuxt", ".svelte-kit", ".astro", ".output", ".turbo",
                ".cache", ".parcel-cache", ".gradle", ".idea", ".vscode", ".tox", ".mypy_cache", ".ruff_cache",
                ".pytest_cache", "coverage", "htmlcov", ".dart_tool", ".pub-cache", "Pods", "DerivedData", "bower_components",
                "jspm_packages", "site-packages", ".terraform", "renv", "packrat"}
GENERATED_SUFFIXES = (".min.js", ".min.css", ".bundle.js", ".chunk.js", ".map", ".d.ts")
_EXTENSIONS = {ext: language for language, exts in LANGUAGES.items() for ext in exts}


@dataclass(frozen=True)
class Census:
    counts: Counter = field(default_factory=Counter)        # language -> source files
    manifests: dict[str, tuple[str, ...]] = field(default_factory=dict)   # language -> manifests found at the root
    extensions: Counter = field(default_factory=Counter)    # extension -> files (the packs' notes use it)

    def total(self) -> int:
        return sum(self.counts.values())


_cache: dict[str, tuple[float, Census]] = {}
_lock = threading.Lock()


def _root_manifests(root: Path) -> dict[str, tuple[str, ...]]:
    try:
        names = sorted(entry.name for entry in os.scandir(root) if entry.is_file())
    except OSError:
        return {}
    found: dict[str, tuple[str, ...]] = {}
    for language, patterns in MANIFESTS.items():
        hits = [name for name in names for pattern in patterns
                if (pattern.startswith("*") and name.lower().endswith(pattern[1:].lower())) or name == pattern]
        if hits:
            found[language] = tuple(dict.fromkeys(hits))
    return found


def _walk(root: Path) -> tuple[Counter, Counter]:
    counts: Counter = Counter()
    extensions: Counter = Counter()
    seen = 0
    stack = [(root, 0)]
    while stack and seen < MAX_FILES:
        folder, depth = stack.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    if depth < MAX_DEPTH and name not in SKIPPED_DIRS and not name.startswith(".") \
                            and not foreign_dirs.foreign(entry.path):      # never a foreign folder (foreign_dirs.py)
                        stack.append((Path(entry.path), depth + 1))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            seen += 1
            lower = name.lower()
            if lower.endswith(GENERATED_SUFFIXES):
                continue
            extension = os.path.splitext(lower)[1]
            language = _EXTENSIONS.get(extension)
            if language:
                counts[language] += 1
                extensions[extension] += 1
            if seen >= MAX_FILES:
                break
    return counts, extensions


def census(root: Path) -> Census:
    """The project's files by language (cached CACHE_TTL_S per root)."""
    key = str(root)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_S:
            return hit[1]
    counts, extensions = _walk(Path(root))
    value = Census(counts, _root_manifests(Path(root)), extensions)
    with _lock:
        _cache[key] = (now, value)
        if len(_cache) > 64:
            _cache.pop(next(iter(_cache)))
    return value


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def primary_language(root: Path | None) -> str:
    """The project's main language ("" = none recognised)."""
    if root is None or not Path(root).is_dir():
        return ""
    found = census(Path(root))
    order = list(LANGUAGES)
    candidates = [language for language in order if language in found.manifests]
    if not candidates:
        candidates = [language for language in order if found.counts.get(language)]
    if not candidates:
        return ""
    return max(candidates, key=lambda language: (found.counts.get(language, 0), -order.index(language)))


def is_language(root: Path, language: str) -> bool:
    return primary_language(root) == language
