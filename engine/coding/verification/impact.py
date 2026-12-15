"""
Test impact selection: which tests can be affected by the changed files.

  - a changed test file selects itself
  - naming conventions: test_<mod>.py, <mod>_test.py, <mod>.test.js/ts, <mod>.spec.js/ts (tests/ mirrors included)
  - import graph (Python imports, JS/TS relative imports/require): tests importing a changed file, directly or
    through other files (bounded depth)
  - Go: the package of the changed file and the packages importing it (go test ./pkg)
  - Rust: the crate of the changed file (cargo test -p crate; #[cfg(test)] modules run with it)
  - configuration files (pytest.ini, package.json, go.mod, Cargo.toml, ...) select the whole suite;
    conftest.py selects the tests below its folder
  - repository index (engine/coding/repo_index, only when a complete index of the project already exists): tests
    that CALL a symbol defined in a changed file, even without importing it directly (fixtures, conftest helpers,
    dynamic imports) — added to the selection above, never removing anything
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
import time
from collections import Counter
from pathlib import Path

from engine.coding.workspace.worktrees import walk_project

PY_SUFFIXES = {".py"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
FULL_SUITE_FILES = {"pytest.ini", "setup.cfg", "tox.ini", "pyproject.toml", "setup.py", "package.json", "tsconfig.json",
                    "go.mod", "go.sum", "Cargo.toml", "Cargo.lock", "requirements.txt", "babel.config.js"}
FULL_SUITE_PREFIXES = ("jest.config.", "vitest.config.", "vite.config.", "requirements")
MAX_GRAPH_FILES = 5000
MAX_DEPTH = 4
JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\(\s*)['"](\.{1,2}/[^'"]+)['"]""")


@dataclass
class Selection:
    files: list[str] = field(default_factory=list)       # relative test files (Python / JS / TS)
    packages: list[str] = field(default_factory=list)    # Go packages ("./dir") or Cargo crates
    full: bool = False                                   # the whole suite is needed
    reasons: dict[str, str] = field(default_factory=dict)   # selected item -> why

    @property
    def empty(self) -> bool:
        return not (self.files or self.packages or self.full)

    def items(self) -> list[str]:
        return [*self.files, *self.packages]

    def merge(self, other: "Selection") -> "Selection":
        return Selection(sorted(set(self.files) | set(other.files)), sorted(set(self.packages) | set(other.packages)),
                         self.full or other.full, {**self.reasons, **other.reasons})

    def describe(self) -> str:
        if self.full:
            return "whole suite"
        return ", ".join(self.items()[:6]) + (f" (+{len(self.items()) - 6})" if len(self.items()) > 6 else "")


# --------------------------------------------------------------------------- #
# Test files
# --------------------------------------------------------------------------- #

def is_test_file(relative: str) -> bool:
    path = Path(relative)
    name = path.name
    if path.suffix == ".py":
        # pytest's default patterns plus Django's tests.py: "test*" also took testing.py / testdata.py (review 2026-10-29)
        return name.startswith("test_") or name.endswith("_test.py") or name in ("test.py", "tests.py")
    if path.suffix in JS_SUFFIXES:
        return bool(re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", name)) or "__tests__" in path.parts
    if path.suffix == ".go":
        return name.endswith("_test.go")
    if path.suffix == ".rs":
        return "tests" in path.parts[:-1]
    return False


def _project_files(root: Path, suffixes: set[str]) -> list[str]:
    files = []
    for relative in walk_project(root):
        if relative.suffix in suffixes:
            files.append(relative.as_posix())
            if len(files) >= MAX_GRAPH_FILES:
                break
    return files


# --------------------------------------------------------------------------- #
# Python import graph
# --------------------------------------------------------------------------- #

_py_imports_cache: dict[str, tuple[float, list[str]]] = {}     # path -> (mtime, names): one entry per file
MAX_IMPORT_CACHE = 50_000                                      # files remembered across projects (then reset)


def _python_imports(path: Path, relative: str) -> list[str]:
    """Dotted names imported by the file (relative imports resolved against its package)."""
    try:
        key, stamp = str(path), path.stat().st_mtime
    except OSError:
        return []
    cached = _py_imports_cache.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError, OSError):
        return []
    package = Path(relative).parent.parts
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = list(package[:len(package) - node.level + 1]) if node.level - 1 <= len(package) else []
                prefix = ".".join([*base, *([node.module] if node.module else [])])
            else:
                prefix = node.module or ""
            if prefix:
                names.append(prefix)
            names += [f"{prefix}.{alias.name}" if prefix else alias.name for alias in node.names if alias.name != "*"]
    if len(_py_imports_cache) >= MAX_IMPORT_CACHE:
        _py_imports_cache.clear()                              # a long-running engine visits many projects
    _py_imports_cache[key] = (stamp, names)
    return names


def _python_module_index(files: list[str]) -> dict[str, list[str]]:
    """Every dotted suffix of a module path -> files ("src/pkg/mod.py" -> "src.pkg.mod", "pkg.mod", "mod")."""
    index: dict[str, list[str]] = {}
    for relative in files:
        parts = list(Path(relative).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        for start in range(len(parts)):
            index.setdefault(".".join(parts[start:]), []).append(relative)
    return index


def python_reverse_graph(root: Path, files: list[str]) -> dict[str, set[str]]:
    """file -> files that import it."""
    index = _python_module_index(files)
    importers: dict[str, set[str]] = {}
    for relative in files:
        for name in _python_imports(root / relative, relative):
            parts = name.split(".")
            for cut in range(len(parts), 0, -1):
                targets = index.get(".".join(parts[:cut]))
                if targets:
                    for target in targets:
                        if target != relative:
                            importers.setdefault(target, set()).add(relative)
                    break
    return importers


# --------------------------------------------------------------------------- #
# JS / TS import graph
# --------------------------------------------------------------------------- #

def _resolve_js(root: Path, importer: str, specifier: str, known: set[str]) -> str | None:
    base = (Path(importer).parent / specifier)
    candidates = [base.as_posix()]
    stem = base.as_posix()
    for suffix in JS_SUFFIXES:
        candidates += [stem + suffix, f"{stem}/index{suffix}"]
    if base.suffix in (".js", ".mjs", ".cjs"):            # TS sources imported with a .js extension
        candidates += [base.with_suffix(s).as_posix() for s in (".ts", ".tsx", ".mts", ".cts")]
    for candidate in candidates:
        normal = Path(candidate)
        parts: list[str] = []
        for part in normal.parts:
            if part == "..":
                if parts:
                    parts.pop()
            elif part != ".":
                parts.append(part)
        relative = "/".join(parts)
        if relative in known:
            return relative
    return None


def js_reverse_graph(root: Path, files: list[str]) -> dict[str, set[str]]:
    known = set(files)
    importers: dict[str, set[str]] = {}
    for relative in files:
        try:
            text = (root / relative).read_text(encoding="utf-8", errors="replace")[:200_000]
        except OSError:
            continue
        for match in JS_IMPORT.finditer(text):
            target = _resolve_js(root, relative, match.group(1), known)
            if target and target != relative:
                importers.setdefault(target, set()).add(relative)
    return importers


# --------------------------------------------------------------------------- #
# Selection
# --------------------------------------------------------------------------- #

def _closure_tests(changed: str, importers: dict[str, set[str]], depth: int = MAX_DEPTH) -> set[str]:
    found: set[str] = set()
    frontier, seen = {changed}, {changed}
    for _ in range(depth):
        following = set()
        for item in frontier:
            for importer in importers.get(item, ()):
                if importer not in seen:
                    seen.add(importer)
                    following.add(importer)
                    if is_test_file(importer):
                        found.add(importer)
        frontier = following
        if not frontier:
            break
    return found


def _named_tests(relative: str, test_files: list[str]) -> set[str]:
    path = Path(relative)
    stem = path.stem
    if path.suffix == ".py":
        names = {f"test_{stem}.py", f"{stem}_test.py", f"tests_{stem}.py"}
        return {t for t in test_files if Path(t).name in names}
    if path.suffix in JS_SUFFIXES:
        pattern = re.compile(rf"^{re.escape(stem)}\.(test|spec)\.[cm]?[jt]sx?$")
        return {t for t in test_files if pattern.match(Path(t).name)}
    return set()


def _go_selection(root: Path, changed: list[str], module: str) -> Selection:
    selection = Selection()
    directories = {Path(c).parent.as_posix() for c in changed if c.endswith(".go")}
    go_files = _project_files(root, {".go"})
    with_tests = {Path(f).parent.as_posix() for f in go_files if f.endswith("_test.go")}
    texts: dict[str, str] = {}                           # every file is read once, whatever the number of packages

    def text_of(file: str) -> str:
        if file not in texts:
            try:
                texts[file] = (root / file).read_text(encoding="utf-8", errors="replace")
            except OSError:
                texts[file] = ""
        return texts[file]

    queue, seen = list(directories), set(directories)
    for _ in range(2 if module else 0):                  # packages importing the changed ones (two levels)
        following = []
        for directory in queue:
            import_path = module if directory == "." else f"{module}/{directory}"
            for file in go_files:
                folder = Path(file).parent.as_posix()
                if folder not in seen and f'"{import_path}"' in text_of(file):
                    seen.add(folder)
                    following.append(folder)
        queue = following
    for directory in sorted(seen):
        if directory in with_tests:
            package = "." if directory == "." else f"./{directory}"
            selection.packages.append(package)
            selection.reasons[package] = "package of a changed file" if directory in directories else "imports a changed package"
    return selection


def _crate_of(root: Path, relative: str) -> str | None:
    folder = (root / relative).parent
    while True:
        manifest = folder / "Cargo.toml"
        if manifest.is_file():
            text = manifest.read_text(encoding="utf-8", errors="replace")
            package = re.search(r"^\[package\][^\[]*?^name\s*=\s*\"([^\"]+)\"", text, re.MULTILINE | re.DOTALL)
            if package:
                return package.group(1)
        if folder == root or root not in folder.parents:
            return None
        folder = folder.parent


def _index_linked_tests(root: Path, changed: list[str], test_files: list[str]) -> dict[str, str]:
    """Test file -> reason, for the tests calling symbols defined in the changed files (repository index)."""
    try:
        from engine.coding.repo_index import existing_index
        index = existing_index(root)
        if index is None:
            return {}
        index.update_paths([root / relative for relative in changed])
        known = set(test_files)
        found: dict[str, str] = {}
        for relative in changed:
            for row in index.query(
                    "SELECT DISTINCT tf.path, t.name FROM symbols t JOIN files f ON f.id = t.file_id "
                    "JOIN refs r ON r.target_id = t.id JOIN files tf ON tf.id = r.file_id "
                    "WHERE f.path = ? AND tf.is_test = 1 AND tf.id != f.id ORDER BY tf.path LIMIT 200", (relative,)):
                if row["path"] in known and row["path"] not in found:
                    found[row["path"]] = f"calls {row['name']} ({relative})"
        return found
    except Exception:                                     # the index is an optional extra source
        return {}


_CO_CHANGE_CACHE: dict[str, tuple[float, dict[str, Counter]]] = {}
CO_CHANGE_TTL_S = 300
CO_CHANGE_MIN_COMMITS = 2


def _co_change_index(root: Path) -> dict[str, Counter]:
    """file -> other files it was committed with (and how often), from the git history (cached a few minutes)."""
    key = str(root)
    cached = _CO_CHANGE_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < CO_CHANGE_TTL_S:
        return cached[1]
    from engine.coding.repo_index.gitinfo import collect

    index: dict[str, Counter] = {}
    facts = collect(root)
    for (a, b), count in (facts.pairs.items() if facts else []):
        index.setdefault(a, Counter())[b] = count
        index.setdefault(b, Counter())[a] = count
    _CO_CHANGE_CACHE[key] = (time.monotonic(), index)
    return index


def co_change_tests(root: Path, sources: list[str], test_files: list[str], min_commits: int = CO_CHANGE_MIN_COMMITS) -> dict[str, str]:
    """Tests that were committed together with the changed sources at least `min_commits` times: test -> reason."""
    tests = set(test_files)
    try:
        index = _co_change_index(root)
    except Exception:                                      # git missing or too slow: the other signals stay
        return {}
    chosen: dict[str, str] = {}
    for source in sources:
        for test, count in sorted(index.get(source, Counter()).items(), key=lambda item: -item[1]):
            if test in tests and count >= min_commits:
                chosen.setdefault(test, f"changed together with {source} in {count} commits")
    return chosen


def select_tests(root: Path, changed: list[str], framework: str = "", go_module: str = "",
                 adapter=None) -> Selection:
    """Tests related to the changed files (paths relative to root). adapter: the Framework of build_adapters.py ones."""
    selection = Selection()
    changed = [c for c in dict.fromkeys(changed) if c]
    if adapter is not None and adapter.name == framework:
        from engine.coding.verification.build_adapters import ADAPTER_FRAMEWORKS, adapter_selection
        if framework in ADAPTER_FRAMEWORKS:
            files, packages, full, reasons = adapter_selection(root, changed, adapter)
            return Selection(files, packages, full, reasons)
    for relative in changed:
        name = Path(relative).name
        if name in FULL_SUITE_FILES or name.startswith(FULL_SUITE_PREFIXES):
            selection.full = True
            selection.reasons["*"] = f"{relative} changed (configuration)"
    if framework in ("npm", "command"):
        if changed:
            selection.full = True                      # these runners cannot select single tests
            selection.reasons.setdefault("*", "the test command cannot select single tests")
        return selection
    if framework == "go":
        return selection.merge(_go_selection(root, changed, go_module))
    if framework == "cargo":
        for relative in changed:
            if relative.endswith(".rs") or Path(relative).name == "Cargo.toml":
                crate = _crate_of(root, relative)
                if crate and crate not in selection.packages:
                    selection.packages.append(crate)
                    selection.reasons[crate] = f"crate of {relative}"
                elif not crate:
                    selection.full = True
        return selection

    python = framework in ("pytest", "unittest") or not framework
    js = framework in ("node", "jest", "vitest") or not framework
    test_files, py_graph, js_graph = _graphs(root, changed, python, js)
    chosen: dict[str, str] = {}
    for relative in changed:
        for test, reason in _file_tests(root, relative, test_files, py_graph, js_graph, python, js).items():
            chosen.setdefault(test, reason)
    sources = [c for c in changed if not is_test_file(c) and Path(c).name != "conftest.py"
               and (Path(c).suffix == ".py" and python or Path(c).suffix in JS_SUFFIXES and js)]
    if sources and test_files:
        for test, reason in _index_linked_tests(root, sources, test_files).items():
            chosen.setdefault(test, reason)
        for test, reason in co_change_tests(root, sources, test_files).items():
            chosen.setdefault(test, reason)
    selection.files = sorted(chosen)
    selection.reasons.update(chosen)
    return selection


def _graphs(root: Path, changed: list[str], python: bool, js: bool) -> tuple[list[str], dict, dict]:
    """(test files, Python importers, JS importers) of the project, built only for the languages changed."""
    files: list[str] = []
    if python and any(c.endswith(".py") for c in changed):
        files += _project_files(root, PY_SUFFIXES)
    if js and any(Path(c).suffix in JS_SUFFIXES for c in changed):
        files += _project_files(root, JS_SUFFIXES)
    test_files = [f for f in files if is_test_file(f)]
    py_graph = python_reverse_graph(root, [f for f in files if f.endswith(".py")]) if python and files else {}
    js_graph = js_reverse_graph(root, [f for f in files if Path(f).suffix in JS_SUFFIXES]) if js and files else {}
    return test_files, py_graph, js_graph


def _file_tests(root: Path, relative: str, test_files: list[str], py_graph: dict, js_graph: dict, python: bool,
                js: bool) -> dict[str, str]:
    """Test file -> reason for ONE changed file: itself, below a conftest, named after it, importing it."""
    chosen: dict[str, str] = {}
    suffix = Path(relative).suffix
    if suffix == ".py" and not python or suffix in JS_SUFFIXES and not js:
        return chosen
    if is_test_file(relative) and (root / relative).exists():
        return {relative: "changed test file"}
    if Path(relative).name == "conftest.py":
        folder = Path(relative).parent.as_posix()
        return {test: f"below the changed {relative}" for test in test_files
                if folder in (".", "") or test.startswith(folder + "/")}
    for test in sorted(_named_tests(relative, test_files)):
        chosen.setdefault(test, f"named after {relative}")
    graph = py_graph if suffix == ".py" else js_graph
    for test in sorted(_closure_tests(relative, graph)):
        chosen.setdefault(test, f"imports {relative}")
    return chosen


def tests_by_file(root: Path, changed: list[str]) -> dict[str, dict[str, str]]:
    """
    The tests covering EACH changed file (Python / JS / TS, paths relative to root): {file: {test: reason}}, the
    graphs built once (the delivery tour, engine/agents/review/tour.py). The same signals as select_tests but the
    co-change history: a file's own tests, not the whole selection.
    """
    changed = [c for c in dict.fromkeys(changed) if c]
    test_files, py_graph, js_graph = _graphs(root, changed, True, True)
    found: dict[str, dict[str, str]] = {}
    for relative in changed:
        tests = _file_tests(root, relative, test_files, py_graph, js_graph, True, True)
        if test_files and not is_test_file(relative) and Path(relative).suffix in PY_SUFFIXES | JS_SUFFIXES \
                and Path(relative).name != "conftest.py":
            for test, reason in _index_linked_tests(root, [relative], test_files).items():
                tests.setdefault(test, reason)
        found[relative] = tests
    return found


def count_test_files(root: Path, framework: str) -> int:
    from engine.coding.verification.build_adapters import ADAPTER_FRAMEWORKS, adapter_count_test_files
    if framework in ADAPTER_FRAMEWORKS:
        return adapter_count_test_files(root, framework)
    suffixes = PY_SUFFIXES if framework in ("pytest", "unittest") else JS_SUFFIXES if framework in (
        "node", "jest", "vitest") else {".go"} if framework == "go" else {".rs"}
    return sum(1 for f in _project_files(root, suffixes) if is_test_file(f)) or 1
