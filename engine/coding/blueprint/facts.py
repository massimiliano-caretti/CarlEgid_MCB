"""
What the project already has, read mechanically: facts for the work's prompt, never needs.

A blueprint written over existing code must not ask again for what is there (a model given a description of an
existing class may build it a second time). This scan lists, for each Python module, its public functions with their
parameters and its public classes, and counts the tests; other languages are listed by file. It reuses the trace's
per-file stamps idea with its own cache (.carlegid/cache/facts.json), so a second scan reads only changed files.
`render` cuts the list to a character budget, the modules with the most public names first.
"""

from __future__ import annotations

import ast
import json
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.blueprint import listing, store
from engine.core.atomic_write import atomic_write

CACHE_FILE = "facts.json"
CACHE_VERSION = 1
PARALLEL_FROM = 200                     # files to parse before a pool of processes pays for itself


@dataclass
class ModuleFacts:
    path: str
    functions: list[str] = field(default_factory=list)       # "name(a, b, *rest)"
    classes: list[str] = field(default_factory=list)         # "Name(method, method)"
    tests: int = 0

    def to_dict(self) -> dict:
        return {"path": self.path, "functions": self.functions, "classes": self.classes, "tests": self.tests}


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = node.args
    names = [item.arg for item in args.posonlyargs + args.args if item.arg not in ("self", "cls")]
    names += [f"*{args.vararg.arg}"] if args.vararg else []
    names += [item.arg for item in args.kwonlyargs]
    names += [f"**{args.kwarg.arg}"] if args.kwarg else []
    return f"{node.name}({', '.join(names)})"


def scan_python(path: str, text: str) -> ModuleFacts:
    facts = ModuleFacts(path)
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return facts
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test"):
                facts.tests += 1
            elif not node.name.startswith("_"):
                facts.functions.append(_signature(node))
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            methods = [item.name for item in node.body
                       if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.name.startswith("_")]
            if node.name.startswith("Test"):
                facts.tests += sum(name.startswith("test") for name in methods)
            else:
                facts.classes.append(f"{node.name}({', '.join(methods[:8])}{', ...' if len(methods) > 8 else ''})")
    return facts


def scan(project: Path | str, files: list[str] | None = None, use_cache: bool = True) -> list[ModuleFacts]:
    root = Path(project)
    files = listing.source_files(root) if files is None else files
    cache_path = store.cache_dir(root) / CACHE_FILE
    cache: dict = {}
    if use_cache:
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            cache = data["files"] if data.get("version") == CACHE_VERSION else {}
        except (OSError, ValueError, KeyError, TypeError):
            cache = {}
    fresh, found, stale = {}, [], []
    for relative in files:
        try:
            stat = (root / relative).stat()
        except OSError:
            continue
        entry = cache.get(relative)
        if not entry or entry.get("m") != stat.st_mtime_ns or entry.get("s") != stat.st_size:
            stale.append((relative, stat.st_mtime_ns, stat.st_size))
            entry = None
        fresh[relative] = entry
    for (relative, mtime, size), facts_of in zip(stale, _parse_all(root, [item[0] for item in stale])):
        fresh[relative] = {"m": mtime, "s": size, **facts_of.to_dict()}
    fresh = {key: value for key, value in fresh.items() if value is not None}
    changed = bool(stale)
    for relative, entry in fresh.items():
        found.append(ModuleFacts(relative, list(entry.get("functions") or []), list(entry.get("classes") or []),
                                 int(entry.get("tests") or 0)))
    if use_cache and (changed or set(fresh) != set(cache)):
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(cache_path, json.dumps({"version": CACHE_VERSION, "files": fresh}, separators=(",", ":")))
    return found


def _parse_one(root: str, relative: str) -> ModuleFacts:
    if not relative.endswith(".py"):
        return ModuleFacts(relative)
    try:
        text = (Path(root) / relative).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ModuleFacts(relative)
    return scan_python(relative, text)


def _parse_chunk(root: str, chunk: list[str]) -> list[ModuleFacts]:
    return [_parse_one(root, relative) for relative in chunk]


def _parse_all(root: Path, files: list[str]) -> list[ModuleFacts]:
    """Each file's facts, in order: a pool of processes for a cold scan of many files (ast.parse is CPU-bound)."""
    python = sum(relative.endswith(".py") for relative in files)
    workers = min(8, os.cpu_count() or 1)
    if python < PARALLEL_FROM or workers < 2:
        return _parse_chunk(str(root), files)
    size = max(50, len(files) // (workers * 4))
    chunks = [files[start:start + size] for start in range(0, len(files), size)]
    try:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            return [facts for part in pool.map(_parse_chunk, [str(root)] * len(chunks), chunks) for facts in part]
    except (OSError, RuntimeError):                       # no processes here (a sandbox): one at a time
        return _parse_chunk(str(root), files)


def render(facts: list[ModuleFacts], budget_chars: int = 4000) -> str:
    """'Already in the project' lines, within the budget: modules with the most public names first."""
    lines = ["Already in the project (existing code: reuse it, never build it again):"]
    used = len(lines[0])
    ranked = sorted(facts, key=lambda item: (-(len(item.functions) + len(item.classes)), item.path))
    left = 0
    for item in ranked:
        parts = item.classes + item.functions
        if not parts and not item.tests:
            continue
        line = f"- {item.path}: {'; '.join(parts) or 'no public names'}" + (f" [{item.tests} tests]" if item.tests
                                                                             else "")
        if used + len(line) + 1 > budget_chars:
            left += 1
            continue
        lines.append(line)
        used += len(line) + 1
    if left:
        lines.append(f"- ... {left} more modules")
    return "\n".join(lines)


__all__ = ["ModuleFacts", "render", "scan", "scan_python"]
