"""
Static analysis of Python code computed with the standard library (ast): the numbers come from the code, never from
the model, and nothing has to be installed.

  complexity(files)      cyclomatic complexity per function (1 + decision points: if / for / while / except / with
                         asserts excluded, boolean operators, comprehensions' ifs, match cases), highest first
  duplicates(files)      functions whose bodies are identical once names of locals and line numbers are ignored
  docstrings(files)      docstring coverage of the public modules / classes / functions, with the missing ones
  annotations(files)     public functions without a return annotation or with unannotated parameters
  async_pitfalls(files)  blocking calls inside `async def` (time.sleep, requests, subprocess, input...), coroutines of
                         the same module called without await, asyncio.create_task results dropped (the task can be
                         garbage-collected), threads started on a target that mutates a global without a lock
  migrations(files)      pydantic v1 and SQLAlchemy 1.x idioms with their v2 replacement

python_files(root, paths) lists the files to analyse (bounded; dependency, cache and hidden folders skipped).
"""

from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from engine.core import foreign_dirs

MAX_FILES = 2000
MAX_FILE_BYTES = 1_000_000
MIN_DUPLICATE_STATEMENTS = 4


@dataclass(frozen=True)
class Finding:
    path: str                    # relative to the project root
    line: int
    name: str                    # function / class / call
    detail: str
    value: int = 0               # e.g. the complexity

    def text(self) -> str:
        return f"{self.path}:{self.line} {self.name}: {self.detail}"


def python_files(root: Path, paths: list[str] | None = None) -> list[Path]:
    """The .py files of the paths (files or folders, relative to root; none = the whole project), bounded."""
    from engine.coding.workspace.paths import IGNORED_DIRS

    targets = [root / p for p in paths or []] or [root]
    found: list[Path] = []
    for target in targets:
        if target.is_file() and target.suffix in (".py", ".pyi"):
            found.append(target)
            continue
        for directory, folders, files in foreign_dirs.walk(target):
            folders[:] = sorted(f for f in folders if f not in IGNORED_DIRS and not f.startswith("."))
            for name in sorted(files):
                if name.endswith(".py"):
                    found.append(Path(directory) / name)
                    if len(found) >= MAX_FILES:
                        return found
    return found


def _parse(path: Path) -> ast.Module | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=str(path))
    except (OSError, SyntaxError, ValueError):
        return None


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _functions(tree: ast.AST):
    """(qualified name, node) of every function, methods as Class.method."""
    def walk(node: ast.AST, prefix: str):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield f"{prefix}{child.name}", child
                yield from walk(child, f"{prefix}{child.name}.")
            elif isinstance(child, ast.ClassDef):
                yield from walk(child, f"{prefix}{child.name}.")
            else:
                yield from walk(child, prefix)
    yield from walk(tree, "")


# --------------------------------------------------------------------------- #
# Complexity and duplicates
# --------------------------------------------------------------------------- #

def cyclomatic(function: ast.AST) -> int:
    """McCabe complexity of one function (nested functions counted separately)."""
    count = 1
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)):
            count += 1
        elif isinstance(node, ast.BoolOp):
            count += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            count += 1 + len(node.ifs)
        elif isinstance(node, ast.match_case):
            count += 1
        stack.extend(ast.iter_child_nodes(node))
    return count


def complexity(root: Path, files: list[Path]) -> list[Finding]:
    found = []
    for path in files:
        tree = _parse(path)
        if tree is None:
            continue
        for name, node in _functions(tree):
            value = cyclomatic(node)
            found.append(Finding(_relative(path, root), node.lineno, name, f"complexity {value}", value))
    return sorted(found, key=lambda f: (-f.value, f.path, f.line))


def grade(value: int) -> str:
    """Radon's letter grades (A 1-5, B 6-10, C 11-20, D 21-30, E 31-40, F 41+)."""
    for limit, letter in ((5, "A"), (10, "B"), (20, "C"), (30, "D"), (40, "E")):
        if value <= limit:
            return letter
    return "F"


class _Normalizer(ast.NodeTransformer):
    """Local names and argument names replaced by their order of appearance: renamed copies still match. Other names
    (builtins, globals, imported functions) are kept: len(x) and sum(x) are different code."""

    def __init__(self, local: set[str]):
        self.local = local
        self.names: dict[str, str] = {}

    def _name(self, name: str) -> str:
        if name not in self.local:
            return name
        return self.names.setdefault(name, f"v{len(self.names)}")

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.copy_location(ast.Name(id=self._name(node.id), ctx=node.ctx), node)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        return ast.copy_location(ast.arg(arg=self._name(node.arg), annotation=None), node)


def _local_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """The arguments and the names the function assigns (its locals)."""
    arguments = function.args
    names = {a.arg for a in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)}
    names |= {a.arg for a in (arguments.vararg, arguments.kwarg) if a is not None}
    names |= {node.id for node in ast.walk(function) if isinstance(node, ast.Name)
              and isinstance(node.ctx, (ast.Store, ast.Del))}
    return names


def _fingerprint(function: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    body = [statement for statement in function.body
            if not (isinstance(statement, ast.Expr) and isinstance(getattr(statement, "value", None), ast.Constant)
                    and isinstance(statement.value.value, str))]            # the docstring does not count
    statements = sum(1 for statement in body for _ in ast.walk(statement) if isinstance(_, ast.stmt))
    if statements < MIN_DUPLICATE_STATEMENTS:
        return None
    module = ast.Module(body=body, type_ignores=[])
    normalized = _Normalizer(_local_names(function)).visit(ast.parse(ast.unparse(module)))
    return hashlib.sha1(ast.dump(normalized, annotate_fields=False).encode()).hexdigest()


def duplicates(root: Path, files: list[Path]) -> list[list[Finding]]:
    """Groups (2 or more) of functions with the same normalized body, biggest groups first."""
    groups: dict[str, list[Finding]] = {}
    for path in files:
        tree = _parse(path)
        if tree is None:
            continue
        for name, node in _functions(tree):
            key = _fingerprint(node)
            if key:
                lines = (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1
                groups.setdefault(key, []).append(Finding(_relative(path, root), node.lineno, name, f"{lines} lines",
                                                          lines))
    return sorted((group for group in groups.values() if len(group) > 1), key=lambda g: (-len(g), -g[0].value))


# --------------------------------------------------------------------------- #
# Documentation and annotations
# --------------------------------------------------------------------------- #

def docstrings(root: Path, files: list[Path]) -> tuple[int, int, list[Finding]]:
    """(documented, total, missing) over the public modules, classes and functions (dunder methods skipped)."""
    documented = total = 0
    missing_items: list[Finding] = []
    for path in files:
        tree = _parse(path)
        if tree is None:
            continue
        relative = _relative(path, root)
        total += 1
        if ast.get_docstring(tree):
            documented += 1
        else:
            missing_items.append(Finding(relative, 1, "module", "no module docstring"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if node.name.startswith("_"):
                continue
            total += 1
            if ast.get_docstring(node):
                documented += 1
            else:
                kind = "class" if isinstance(node, ast.ClassDef) else "function"
                missing_items.append(Finding(relative, node.lineno, node.name, f"{kind} without a docstring"))
    return documented, total, missing_items


def annotations(root: Path, files: list[Path]) -> tuple[int, list[Finding]]:
    """(public functions checked, the ones missing annotations)."""
    checked = 0
    found: list[Finding] = []
    for path in files:
        tree = _parse(path)
        if tree is None:
            continue
        for name, node in _functions(tree):
            if node.name.startswith("_") and node.name != "__init__":
                continue
            checked += 1
            arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            unannotated = [a.arg for a in arguments if a.annotation is None and a.arg not in ("self", "cls")]
            for extra in (node.args.vararg, node.args.kwarg):
                if extra is not None and extra.annotation is None:
                    unannotated.append(extra.arg)
            problems = []
            if node.returns is None and node.name != "__init__":
                problems.append("no return annotation")
            if unannotated:
                problems.append("unannotated: " + ", ".join(unannotated))
            if problems:
                found.append(Finding(_relative(path, root), node.lineno, name, "; ".join(problems)))
    return checked, found


# --------------------------------------------------------------------------- #
# asyncio / threading pitfalls
# --------------------------------------------------------------------------- #

BLOCKING_CALLS = {
    "time.sleep": "await asyncio.sleep(...)",
    "requests.get": "an async client (httpx.AsyncClient / aiohttp) or asyncio.to_thread",
    "requests.post": "an async client (httpx.AsyncClient / aiohttp) or asyncio.to_thread",
    "requests.put": "an async client (httpx.AsyncClient / aiohttp) or asyncio.to_thread",
    "requests.delete": "an async client (httpx.AsyncClient / aiohttp) or asyncio.to_thread",
    "requests.request": "an async client (httpx.AsyncClient / aiohttp) or asyncio.to_thread",
    "urllib.request.urlopen": "an async client or asyncio.to_thread",
    "subprocess.run": "asyncio.create_subprocess_exec",
    "subprocess.call": "asyncio.create_subprocess_exec",
    "subprocess.check_output": "asyncio.create_subprocess_exec",
    "os.system": "asyncio.create_subprocess_shell",
    "input": "asyncio.to_thread(input, ...)",
    "socket.create_connection": "asyncio.open_connection",
}


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _awaited_calls(function: ast.AST) -> set[int]:
    return {id(node.value) for node in ast.walk(function) if isinstance(node, ast.Await)}


def async_pitfalls(root: Path, files: list[Path]) -> list[Finding]:
    found: list[Finding] = []
    for path in files:
        tree = _parse(path)
        if tree is None:
            continue
        relative = _relative(path, root)
        coroutines = {node.name for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)}
        for name, function in _functions(tree):
            if not isinstance(function, ast.AsyncFunctionDef):
                continue
            awaited = _awaited_calls(function)
            # a coroutine object passed on, stored or returned is awaited elsewhere (gather, a task list, the caller)
            passed = {id(arg) for node in ast.walk(function) if isinstance(node, ast.Call)
                      for arg in [*node.args, *(k.value for k in node.keywords)]}
            passed |= {id(node.value) for node in ast.walk(function)
                       if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return, ast.Yield, ast.NamedExpr))}
            passed |= {id(element) for node in ast.walk(function) if isinstance(node, (ast.List, ast.Tuple, ast.Set))
                       for element in node.elts}
            for node in ast.walk(function):
                if not isinstance(node, ast.Call):
                    continue
                called = _dotted(node.func)
                if called in BLOCKING_CALLS:
                    found.append(Finding(relative, node.lineno, name,
                                         f"blocking {called}() inside async def: use {BLOCKING_CALLS[called]}"))
                elif called in coroutines and id(node) not in awaited and id(node) not in passed:
                    found.append(Finding(relative, node.lineno, name,
                                         f"coroutine {called}() called without await (it never runs)"))
            for node in ast.walk(function):
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and \
                        _dotted(node.value.func) in ("asyncio.create_task", "asyncio.ensure_future", "loop.create_task"):
                    found.append(Finding(relative, node.lineno, name,
                                         "task created and dropped: keep a reference (a set of tasks, or a TaskGroup) "
                                         "or it can be garbage-collected before it finishes"))
        found += _thread_globals(tree, relative)
    return found


def _thread_globals(tree: ast.Module, relative: str) -> list[Finding]:
    """threading.Thread(target=f) where f assigns a `global` without any `with <lock>` around it."""
    functions = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _dotted(node.func) in ("threading.Thread", "Thread")):
            continue
        target = next((k.value for k in node.keywords if k.arg == "target"), None)
        function = functions.get(_dotted(target)) if target is not None else None
        if function is None:
            continue
        shared = {name for item in ast.walk(function) if isinstance(item, ast.Global) for name in item.names}
        locked = any(isinstance(item, ast.With) for item in ast.walk(function))
        if shared and not locked:
            found.append(Finding(relative, node.lineno, function.name,
                                 f"thread target changes the global(s) {', '.join(sorted(shared))} without a lock "
                                 "(threading.Lock / queue.Queue)"))
    return found


# --------------------------------------------------------------------------- #
# Known migrations
# --------------------------------------------------------------------------- #

MIGRATIONS: list[tuple[str, re.Pattern, str]] = [
    ("pydantic v2", re.compile(r"@validator\("), "@field_validator (mode='before' for pre=True)"),
    ("pydantic v2", re.compile(r"@root_validator\b"), "@model_validator(mode='before' | 'after')"),
    ("pydantic v2", re.compile(r"\.parse_obj\("), "Model.model_validate(...)"),
    ("pydantic v2", re.compile(r"\.parse_raw\("), "Model.model_validate_json(...)"),
    ("pydantic v2", re.compile(r"\.(?:dict|json)\(\s*(?:exclude|include|by_alias|exclude_none|\))"),
     ".model_dump() / .model_dump_json()"),
    ("pydantic v2", re.compile(r"\.copy\(\s*update="), ".model_copy(update=...)"),
    ("pydantic v2", re.compile(r"^\s+class Config\s*:", re.MULTILINE), "model_config = ConfigDict(...)"),
    ("pydantic v2", re.compile(r"\bconstr\(|\bconint\("), "Annotated[str, StringConstraints(...)] / Field(...)"),
    ("SQLAlchemy 2", re.compile(r"\.query\("), "select(Model).where(...) with session.execute / session.scalars"),
    ("SQLAlchemy 2", re.compile(r"\bengine\.execute\(|\bconnection\.execute\(\s*['\"]"),
     "with engine.connect() as conn: conn.execute(text(...))"),
    ("SQLAlchemy 2", re.compile(r"from sqlalchemy\.ext\.declarative import declarative_base"),
     "from sqlalchemy.orm import DeclarativeBase (class Base(DeclarativeBase))"),
    ("SQLAlchemy 2", re.compile(r"\bColumn\("), "Mapped[...] = mapped_column(...) (typed mappings)"),
    ("Python 3", re.compile(r"\bdatetime\.utcnow\(\)"), "datetime.now(timezone.utc) (utcnow is deprecated in 3.12)"),
    ("Python 3", re.compile(r"\basyncio\.get_event_loop\(\)"), "asyncio.run / asyncio.get_running_loop()"),
    ("Python 3", re.compile(r"\bpkg_resources\b"), "importlib.metadata / importlib.resources"),
    ("Python 3", re.compile(r"from distutils\b|import distutils\b"), "setuptools / sysconfig (distutils removed in 3.12)"),
]


def _imports(text: str) -> set[str]:
    return set(re.findall(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", text, re.MULTILINE))


def migrations(root: Path, files: list[Path]) -> list[Finding]:
    found = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:MAX_FILE_BYTES]
        except OSError:
            continue
        imported = _imports(text)
        for target, pattern, replacement in MIGRATIONS:
            if target == "pydantic v2" and "pydantic" not in imported:
                continue
            if target == "SQLAlchemy 2" and "sqlalchemy" not in imported:
                continue
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                found.append(Finding(_relative(path, root), line, target,
                                     f"`{match.group(0).strip()}` -> {replacement}"))
    return found
