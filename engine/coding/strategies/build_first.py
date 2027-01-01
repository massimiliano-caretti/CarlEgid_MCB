"""
JavaScript tests that import the COMPILED code: the build comes first.

A TypeScript project often tests what it ships: `import { format } from "../build/src/duration.js"`, tests run with
`tsc -p . && node --test`. run_tests and the verification ran `node --test` alone: right code was red ("Cannot find
module ../build/src/duration.js") when nothing had been built, and, worse, code just broken or just fixed was judged on
the output of the build before it (scripts/bench/perfect_model.py, 2026-12-26: two TypeScript tasks out of two).

with_build(command, root, tests) puts the project's own build before the command when all of this holds:
  - tsconfig.json at the root has an outDir and a test file imports from inside it;
  - an imported file is missing, or older than a source (a build that is up to date costs nothing);
  - the build can be run: the "build" script of package.json, else tsc (the project's, then the computer's).
A build that fails stops the run and its errors are the result, as with the `&&` of the project's own command. Everything
else, and Windows, is the command as given.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
from pathlib import Path

from engine.core import foreign_dirs

MAX_TESTS = 200
MAX_SOURCES = 5000
MAX_FILE_BYTES = 256_000
OUT_DIR = re.compile(r'^[^\n/]*"outDir"\s*:\s*"([^"]+)"', re.MULTILINE)      # tsconfig.json is JSON with comments
IMPORTED = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)["'](\.{1,2}/[^"'\n]+)["']""")
SOURCES = (".ts", ".tsx", ".mts", ".cts", ".json")
BUILDS = re.compile(r"\btsc\b|\bbuild\b|\bcompile\b")


def with_build(command: list[str], root: Path, tests: list[str]) -> list[str]:
    """The command, after the build its tests need (the same command when they need none)."""
    if os.name == "nt":
        return command
    try:
        build = build_needed(Path(root), tests)
    except OSError:
        return command
    # "$@" keeps every argument of the run as it is: names of tests may hold any character
    return ["/bin/bash", "-c", f'{shlex.join(build)} && exec "$@"', "build", *command] if build else command


def build_needed(root: Path, tests: list[str]) -> list[str]:
    """The build to run first ([] = none needed, or none that can run)."""
    config = root / "tsconfig.json"
    if not config.is_file():
        return []
    found = OUT_DIR.search(config.read_text(encoding="utf-8", errors="replace"))
    if found is None:
        return []
    out = Path(os.path.normpath(root / found.group(1)))
    if out == root or not out.is_relative_to(root):          # compiled next to the sources, or outside the project
        return []
    imported = _imported_from(out, root, tests)
    if not imported or _up_to_date(imported, root, out):
        return []
    return _build_command(root)


def _imported_from(out: Path, root: Path, tests: list[str]) -> list[Path]:
    found: set[Path] = set()
    for test in tests[:MAX_TESTS]:
        path = root / test.partition("::")[0]
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            continue
        for name in IMPORTED.findall(path.read_text(encoding="utf-8", errors="replace")):
            target = Path(os.path.normpath(path.parent / name))
            if target.is_relative_to(out):
                found.add(target)
    return sorted(found)


def _up_to_date(imported: list[Path], root: Path, out: Path) -> bool:
    if not all(path.is_file() for path in imported):
        return False
    built = min(path.stat().st_mtime_ns for path in imported)
    seen = 0
    for folder, folders, names in foreign_dirs.walk(root):
        folders[:] = [d for d in folders if d != "node_modules" and not d.startswith(".") and Path(folder) / d != out]
        for name in names:
            if not name.endswith(SOURCES):
                continue
            seen += 1
            if seen > MAX_SOURCES or (Path(folder) / name).stat().st_mtime_ns > built:
                return False
    return True


def _build_command(root: Path) -> list[str]:
    scripts = _scripts(root)
    if scripts.get("build") and shutil.which("npm"):
        return ["npm", "run", "build", "--silent"]
    local = root / "node_modules" / ".bin" / "tsc"
    compiler = str(local) if local.exists() else shutil.which("tsc")
    return [compiler, "-p", "."] if compiler else []


def _scripts(root: Path) -> dict:
    try:
        scripts = json.loads((root / "package.json").read_text(encoding="utf-8")).get("scripts")
    except (OSError, ValueError, AttributeError):
        return {}
    return scripts if isinstance(scripts, dict) else {}


def npm_test_builds(root: Path) -> bool:
    """`npm test` already builds (its own script, or a pretest): nothing to put before it."""
    scripts = _scripts(root)
    return bool(scripts.get("pretest")) or bool(BUILDS.search(str(scripts.get("test") or "")))


__all__ = ["build_needed", "npm_test_builds", "with_build"]
