"""
Where the tests of a folder really are, when its root does not say it.

Probe of 2026-12-26 on small layouts: run_tests answered "no tests recognized" for a Go module in srv/ and for Python
packages in one/ and two/, also with the exact test file as target, and gave web/a.test.js of a Python project with a
JavaScript front end to pytest. The nearest folder with the manifest of the target's language is the one to run in.

  project_of(root, target)      (folder, target inside it) for a target that belongs to a project below root, else None
  subprojects(root)             the folders below root (two levels) that hold a project with a manifest
  other_language(framework, target)   the target is a file of a language the chosen runner does not run
  is_js_test(folder, relative)  a JavaScript / TypeScript test file by its name, or by a name node also accepts
                                (test.js, test-x.js, x_test.js, anything in test/) when the file uses node:test
  nested_python_tests(root)     Python tests in folders pytest finds but the usual places do not show, tests.py included
  python_files_option(root)     what makes pytest collect the tests.py of a project that has no test_*.py
  is_django(root)               its tests need its settings: `python manage.py test`, not a bare pytest
  node_reads_typescript()       this node runs .ts files as they are (Debian's 22 does not, 22.18 of nodejs.org does)
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
from pathlib import Path

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.core import foreign_dirs

MANIFESTS = {"python": ("pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini"), "js": ("package.json",),
             "go": ("go.mod",), "rust": ("Cargo.toml",)}
SUFFIXES = {".py": "python", ".go": "go", ".rs": "rust",
            **dict.fromkeys((".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"), "js")}
RUNS = {"pytest": "python", "unittest": "python", "go": "go", "cargo": "rust",
        **dict.fromkeys(("node", "npm", "jest", "vitest", "jsworkspace", "deno", "bun"), "js")}
MAX_LISTED = 8
JS_TEST_NAME = re.compile(r"\.(?:test|spec)\.[cm]?[jt]sx?$")
NODE_TEST_NAME = re.compile(r"(?:^|/)(?:test|test-[^/]+|[^/]+[-_]test|(?:test|tests|__tests__)/(?:.*/)?[^/]+)\.[cm]?[jt]s$")
PYTHON_TEST_NAME = re.compile(r"^(?:test_.*|.*_test)\.py$")
DJANGO_NAME = "tests.py"                                  # also what unittest's own discovery takes
PYTHON_TEST = re.compile(r"^\s*(?:async\s+)?def\s+test|^class\s+\w*Test", re.MULTILINE)
TYPESCRIPT = re.compile(r"\.(?:[cm]?ts|tsx)$")
MAX_DEPTH = 4


def language_of(target: str) -> str:
    return SUFFIXES.get(Path(target.partition("::")[0]).suffix.lower(), "")


def other_language(framework: str, target: str) -> bool:
    wanted, runs = language_of(target), RUNS.get(framework, "")
    return bool(wanted and runs and wanted != runs)


def project_of(root: Path, target: str) -> tuple[Path, str] | None:
    file, separator, test = target.partition("::")
    try:
        path = (root / file).resolve() if file else None
        if path is None or not path.exists() or not path.is_relative_to(root.resolve()) or path == root.resolve():
            return None
    except (OSError, ValueError):
        return None
    language = language_of(target)
    names = MANIFESTS[language] if language else tuple(name for group in MANIFESTS.values() for name in group)
    folder = path if path.is_dir() else path.parent
    while folder != root.resolve() and folder != folder.parent:
        if any((folder / name).is_file() for name in names):
            inside = path.relative_to(folder).as_posix()
            return folder, ("" if inside == "." else inside) + separator + test
        folder = folder.parent
    return None


def subprojects(root: Path) -> list[str]:
    found: list[str] = []
    for folder, folders, files in foreign_dirs.walk(root):
        relative = os.path.relpath(folder, root)
        depth = 0 if relative == "." else relative.count(os.sep) + 1
        if depth and any(name in files for group in MANIFESTS.values() for name in group):
            found.append(Path(relative).as_posix())
            folders[:] = []
            continue
        folders[:] = [] if depth >= 2 else sorted(d for d in folders if d not in IGNORED_DIRS and not d.startswith("."))
    return found


@functools.lru_cache(maxsize=4)
def _reads_typescript(node: str) -> bool:
    try:
        run = subprocess.run([node, "-p", "Boolean(process.features.typescript)"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return run.stdout.strip() == "true"


def node_reads_typescript() -> bool:
    node = shutil.which("node")
    return bool(node) and _reads_typescript(node)


def is_js_test(root: Path, relative: str) -> bool:
    if JS_TEST_NAME.search(relative):
        return True
    if not NODE_TEST_NAME.search(relative):
        return False
    try:
        with (root / relative).open(encoding="utf-8", errors="replace") as file:
            return "node:test" in file.read(4000)         # a helper in test/, or another runner's file, is not one
    except OSError:
        return False


def _python_test_names(root: Path) -> tuple[bool, bool]:
    """(a file pytest takes by itself, a tests.py with tests in it); stops at the first of the first kind."""
    django_name = False
    for folder, folders, files in foreign_dirs.walk(root):
        if any(PYTHON_TEST_NAME.match(name) for name in files):
            return True, django_name
        django_name = django_name or (DJANGO_NAME in files and _defines_tests(Path(folder) / DJANGO_NAME))
        relative = os.path.relpath(folder, root)
        deep = relative != "." and relative.count(os.sep) + 1 >= MAX_DEPTH
        folders[:] = [] if deep else sorted(d for d in folders if d not in IGNORED_DIRS and not d.startswith("."))
    return False, django_name


def _defines_tests(path: Path) -> bool:
    try:
        return bool(PYTHON_TEST.search(path.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


def nested_python_tests(root: Path) -> bool:
    return any(_python_test_names(root))


def python_files_option(root: Path) -> list[str]:
    """Only where pytest alone would collect nothing: a project's own choice of names is never changed."""
    usual, django_name = _python_test_names(root)
    return ["-o", f"python_files=test_*.py *_test.py {DJANGO_NAME}"] if django_name and not usual else []


def is_django(root: Path) -> bool:
    try:
        return "django" in (root / "manage.py").read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return False


def where_to_run(folders: list[str]) -> str:
    """The advice of run_tests when only folders below the root hold projects."""
    more = f" (+{len(folders) - MAX_LISTED} more)" if len(folders) > MAX_LISTED else ""
    return (f"the projects are in its folders: {', '.join(folders[:MAX_LISTED])}{more}. "
            f"Run them one at a time with path, e.g. path \"{folders[0]}\"")


__all__ = ["PYTHON_TEST_NAME", "is_django", "is_js_test", "language_of", "nested_python_tests",
           "node_reads_typescript", "other_language", "project_of", "python_files_option", "subprojects",
           "TYPESCRIPT", "where_to_run"]
