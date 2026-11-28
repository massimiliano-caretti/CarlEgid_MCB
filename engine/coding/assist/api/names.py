"""
Which external names an edit starts using (engine/coding/assist/api_cards.py): Python (ast, regex fallback),
JS / TS import bindings, Go imports; project-local modules and monorepo packages are skipped.
"""

from __future__ import annotations

import ast
import difflib
import logging
import os
import re
import sys
import time
from collections import deque
from pathlib import Path

from engine.coding.assist.api.model import GO_SUFFIXES, MAX_NAMES, PY_SUFFIXES, ApiName, _read_json
from engine.coding.turn.project_knowledge import JS_SUFFIXES, _is_local_python, _js_imports, _js_package, _python_imports

logger = logging.getLogger(__name__)


def changed_lines(before: str | None, after: str) -> set[int]:
    """1-based numbers of the lines of `after` that are new or changed with respect to `before`."""
    after_lines = after.splitlines()
    if before is None:
        return set(range(1, len(after_lines) + 1))
    matcher = difflib.SequenceMatcher(None, before.splitlines(), after_lines, autojunk=False)
    changed: set[int] = set()
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            changed.update(range(j1 + 1, j2 + 1))
    return changed


def _add(found: dict[str, ApiName], item: ApiName, line: int) -> None:
    current = found.setdefault(item.name, item)
    current.lines.add(line)
    current.soft = current.soft and item.soft          # a direct use makes the name certain
    current.keywords |= item.keywords


def _python_stdlib(top: str) -> bool:
    return top in getattr(sys, "stdlib_module_names", ()) or top in sys.builtin_module_names


LOCAL_SCAN_DEPTH = 4                # monorepo scan: folder depth below the root
LOCAL_SCAN_DIRS = 3000              # folders visited at most
LOCAL_SCAN_TTL_S = 30.0
LOCAL_SKIPPED_DIRS = {"node_modules", ".git", ".venv", "venv", "env", "__pycache__", "dist", "build", "target",
                      "vendor", "site-packages", ".tox", ".mypy_cache", ".ruff_cache", ".next", ".nuxt", "coverage"}
PYTHON_PACKAGE_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg")
_local_cache: dict[str, tuple[float, set[str], set[str]]] = {}


def project_local_names(root: Path) -> tuple[set[str], set[str]]:
    """
    (Python top-level packages / modules, JS package names) defined anywhere in the project, for monorepos whose
    packages live in subfolders (packages/core/core/__init__.py, libs/x/src/x, packages/ui/package.json). Bounded
    walk, cached for a few seconds per root.
    """
    key = str(root)
    cached = _local_cache.get(key)
    if cached and time.monotonic() - cached[0] < LOCAL_SCAN_TTL_S:
        return cached[1], cached[2]
    python: set[str] = set()
    js: set[str] = set()
    queue: deque[tuple[Path, int]] = deque([(Path(root), 0)])
    visited = 0
    while queue and visited < LOCAL_SCAN_DIRS:
        folder, depth = queue.popleft()
        visited += 1
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        names = {entry.name for entry in entries}
        if "package.json" in names and depth > 0:
            package = _read_json(folder / "package.json").get("name")
            if isinstance(package, str) and package:
                js.add(package)
        package_root = depth > 0 and (bool(names & set(PYTHON_PACKAGE_MARKERS)) or folder.name == "src")
        if depth > 0 and any(name.endswith(".py") for name in names):
            python.add(folder.name)                   # a package (namespace or not) somewhere in the tree
        for entry in entries:
            if entry.name.startswith(".") or entry.name in LOCAL_SKIPPED_DIRS or entry.name.endswith(".egg-info"):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if depth > 0 and os.path.isfile(os.path.join(entry.path, "__init__.py")):
                    python.add(entry.name)
                if depth < LOCAL_SCAN_DEPTH:
                    queue.append((Path(entry.path), depth + 1))
            elif package_root and entry.name.endswith(".py") and entry.name != "setup.py":
                python.add(entry.name[:-3])
    if len(_local_cache) > 32:
        _local_cache.clear()
    _local_cache[key] = (time.monotonic(), python, js)
    return python, js


def _python_local(root: Path, path: Path, top: str) -> bool:
    return (_is_local_python(root, top) or (path.parent / f"{top}.py").is_file() or (path.parent / top).is_dir()
            or top in project_local_names(root)[0])


def _chain(node: ast.AST, bindings: dict[str, str]) -> tuple[str, bool] | None:
    """Qualified name of an attribute chain rooted at an imported binding: (name, reached through a call)."""
    attrs: list[str] = []
    soft = False
    while True:
        if isinstance(node, ast.Attribute):
            attrs.append(node.attr)
            node = node.value
        elif isinstance(node, ast.Call) and attrs:
            callee = node.func
            last = callee.attr if isinstance(callee, ast.Attribute) else getattr(callee, "id", "")
            if not last[:1].isupper():                   # only X(...).attr where X looks like a class
                return None
            soft = True
            node = callee
        elif isinstance(node, ast.Name):
            base = bindings.get(node.id)
            return (".".join([base, *reversed(attrs)]), soft) if base else None
        else:
            return None


def _python_uses_ast(tree: ast.Module, bindings: dict[str, str]) -> list[tuple[str, bool, int]]:
    uses: list[tuple[str, bool, int]] = []
    inner: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
            inner.add(id(node.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            uses += [(alias.name, False, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            uses += [(f"{node.module}.{alias.name}", False, node.lineno) for alias in node.names if alias.name != "*"]
        elif isinstance(node, ast.Attribute) and id(node) not in inner and isinstance(node.ctx, ast.Load):
            chain = _chain(node, bindings)
            if chain:
                uses.append((chain[0], chain[1], node.lineno))
    return uses


def _python_keywords(tree: ast.Module, bindings: dict[str, str]) -> dict[str, set[str]]:
    """{qualified name: keyword arguments} of the calls of imported names (`f(x, key=1)`, `np.f(key=1)`)."""
    keywords: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not any(kw.arg for kw in node.keywords):
            continue
        if isinstance(node.func, ast.Attribute):
            chain = _chain(node.func, bindings)
            name = chain[0] if chain else None
        else:
            name = bindings.get(node.func.id) if isinstance(node.func, ast.Name) else None
        if name:
            keywords.setdefault(name, set()).update(kw.arg for kw in node.keywords if kw.arg)
    return keywords


def _python_uses_regex(text: str, bindings: dict[str, str]) -> list[tuple[str, bool, int]]:
    uses: list[tuple[str, bool, int]] = []
    for number, line in enumerate(text.splitlines(), 1):
        for alias, qualified in bindings.items():
            for match in re.finditer(rf"(?<![\w.]){re.escape(alias)}((?:\.[A-Za-z_]\w*)+)", line):
                uses.append((qualified + match.group(1), False, number))
    return uses


def python_names(root: Path, path: Path, text: str) -> dict[str, ApiName]:
    """External names a Python text uses (imports + attribute chains through imported names)."""
    aliases, names = _python_imports(text)
    bindings = {**aliases, **names}
    keywords: dict[str, set[str]] = {}
    try:
        tree = ast.parse(text)
        uses = _python_uses_ast(tree, bindings)
        keywords = _python_keywords(tree, bindings)
    except (SyntaxError, ValueError, RecursionError):
        uses = _python_uses_regex(text, bindings)
    found: dict[str, ApiName] = {}
    for name, soft, line in uses:
        top = name.split(".")[0]
        if not top or _python_local(root, path, top):
            continue
        _add(found, ApiName("python", name, top, _python_stdlib(top), soft, keywords=set(keywords.get(name, ()))), line)
    return found


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def js_names(root: Path, path: Path, text: str) -> dict[str, ApiName]:
    """External names a JS/TS text calls: `alias.member(` through an import / require and named imports `name(`."""
    aliases, names = _js_imports(text)
    local = project_local_names(root)[1]
    found: dict[str, ApiName] = {}
    for alias, module in aliases.items():
        package = _js_package(module)
        if not package or package in local:
            continue
        for match in re.finditer(rf"(?<![\w.$]){re.escape(alias)}\.([A-Za-z_$][\w$]*)\s*\(", text):
            _add(found, ApiName("js", f"{module}.{match.group(1)}", package, module=module),
                 _line_of(text, match.start()))
    for binding, qualified in names.items():
        module, _, original = qualified.rpartition(".")
        package = _js_package(module)
        if not package or original == "default" or package in local:
            continue
        pattern = rf"(?<![\w.$]){re.escape(binding)}(?:\s*\(|\.([A-Za-z_$][\w$]*)\s*\()"
        for match in re.finditer(pattern, text):
            member = f".{match.group(1)}" if match.group(1) else ""
            _add(found, ApiName("js", f"{module}.{original}{member}", package, module=module),
                 _line_of(text, match.start()))
    return found


GO_IMPORT_BLOCK = re.compile(r"^import\s*\((.*?)^\)", re.MULTILINE | re.DOTALL)
GO_IMPORT_LINE = re.compile(r'^\s*(?:import\s+)?([\w.]+\s+)?"([^"]+)"', re.MULTILINE)


def _go_module_path(root: Path) -> str:
    try:
        match = re.search(r"^module\s+(\S+)", (root / "go.mod").read_text(errors="replace"), re.MULTILINE)
    except OSError:
        return ""
    return match.group(1) if match else ""


def _go_default_alias(import_path: str) -> str:
    """Package name Go binds for an import path without alias (best effort: last segment, vN / go- / .vN dropped)."""
    parts = import_path.split("/")
    last = parts[-2] if re.fullmatch(r"v\d+", parts[-1]) and len(parts) > 1 else parts[-1]
    last = last[3:] if last.startswith("go-") else last
    return last.split(".")[0].replace("-", "")


def go_names(root: Path, path: Path, text: str) -> dict[str, ApiName]:
    """External names a Go text uses: `alias.Exported` through its imports (the project's own module skipped)."""
    own = _go_module_path(root)
    imports: dict[str, str] = {}
    blocks = [m.group(1) for m in GO_IMPORT_BLOCK.finditer(text)]
    singles = re.findall(r'^import\s+((?:[\w.]+\s+)?"[^"]+")', text, re.MULTILINE)
    for chunk in blocks + singles:
        for match in GO_IMPORT_LINE.finditer(chunk):
            alias, import_path = (match.group(1) or "").strip(), match.group(2)
            if alias in ("_", ".") or (own and (import_path == own or import_path.startswith(own + "/"))):
                continue
            imports[alias or _go_default_alias(import_path)] = import_path
    found: dict[str, ApiName] = {}
    for alias, import_path in imports.items():
        stdlib = "." not in import_path.split("/")[0]
        for match in re.finditer(rf"(?<![\w.]){re.escape(alias)}\.([A-Z]\w*)", text):
            _add(found, ApiName("go", f"{import_path}.{match.group(1)}", import_path, stdlib),
                 _line_of(text, match.start()))
    return found


def language_of(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in PY_SUFFIXES:
        return "python"
    if suffix in JS_SUFFIXES:
        return "js"
    if suffix in GO_SUFFIXES:
        return "go"
    return ""


def new_names(root: Path, path: Path, before: str | None, after: str) -> list[ApiName]:
    """External names the edit starts using: absent before, or used on a changed line. Capped at MAX_NAMES."""
    extractor = {"python": python_names, "js": js_names, "go": go_names}.get(language_of(path))
    if extractor is None or not after:
        return []
    try:
        now = extractor(root, path, after)
        old = extractor(root, path, before) if before else {}
    except Exception as exc:                       # a helper never breaks the turn
        logger.debug("api card: name extraction failed for %s: %s", path, exc)
        return []
    changed = changed_lines(before, after)
    fresh = [item for name, item in now.items() if name not in old or item.lines & changed]
    fresh.sort(key=lambda item: min(item.lines))
    return fresh[:MAX_NAMES]
