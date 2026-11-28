"""
The export tree as scripts/dev/sync_export.py exported() draws it, for the fresh-installation checks.

    exported_files(root)            the tracked files of this checkout that the export carries
    copy_export(root, target)       those files (their working-tree content) copied into `target`
    missing_imports(root)           every import (and import_module / "module:attr" string) of an exported Python
                                    file that names a module of this repository the export does not carry
"""

from __future__ import annotations

import ast
import importlib.util
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PACKAGES = ("engine", "integrations", "scripts", "tests", "eval", "bench", "interface", "config", "docs")


@lru_cache(maxsize=4)
def _exported_rule(root: Path):
    spec = importlib.util.spec_from_file_location("_sync_export_rules", root / "scripts" / "dev" / "sync_export.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.exported


def tracked_files(root: Path) -> list[str]:
    """The files of this checkout as the next commit would hold them: tracked, and new ones git does not ignore."""
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root,
                            capture_output=True, check=True).stdout
    return sorted({path for path in listed.decode("utf-8").split("\0") if path})


def exported_files(root: Path) -> list[str]:
    exported = _exported_rule(root)
    return [path for path in tracked_files(root) if exported(path) and (root / path).is_file()]


def copy_export(root: Path, target: Path) -> int:
    """Copies the exported files into `target` (executable bits kept). Returns how many."""
    files = exported_files(root)
    for path in files:
        destination = target / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / path, destination)
    return len(files)


# --------------------------------------------------------------------------- #
# Imports of the exported code
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class MissingImport:
    source: str          # the exported file
    line: int
    module: str          # the module it names
    target: str          # the repository file that module is, which the export does not carry
    guarded: bool        # inside a try whose handler catches ImportError (a feature silently missing)

    def __str__(self) -> str:
        return f"{self.source}:{self.line}: {self.module} -> {self.target}{' (guarded)' if self.guarded else ''}"


def _module_file(root: Path, module: str, tracked: set[str]) -> str | None:
    """The tracked file (module.py or package/__init__.py) a dotted name is, or None."""
    parts = module.split(".")
    if parts[0] not in PACKAGES:
        return None
    base = "/".join(parts)
    for candidate in (f"{base}.py", f"{base}/__init__.py"):
        if candidate in tracked:
            return candidate
    return None


def _package_of(path: str) -> list[str]:
    parts = path.removesuffix(".py").split("/")
    return parts[:-1] if parts[-1] != "__init__" else parts[:-1]


def _catches_import_error(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(name, ast.Name) and name.id in ("ImportError", "ModuleNotFoundError", "Exception")
               for name in names)


def _imported_names(tree: ast.AST, path: str) -> list[tuple[int, str, bool]]:
    """(line, dotted module, guarded) of every import of a module, with "from a import b" also as a.b."""
    found: list[tuple[int, str, bool]] = []
    guarded_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and any(_catches_import_error(handler) for handler in node.handlers):
            for inner in node.body:
                guarded_nodes.update(id(child) for child in ast.walk(inner))
    for node in ast.walk(tree):
        guarded = id(node) in guarded_nodes
        if isinstance(node, ast.Import):
            found += [(node.lineno, alias.name, guarded) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                package = _package_of(path)[: len(_package_of(path)) - node.level + 1]
                base = ".".join(package + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            found.append((node.lineno, base, guarded))
            found += [(node.lineno, f"{base}.{alias.name}", guarded) for alias in node.names if alias.name != "*"]
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            function = node.func
            name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
            if name in ("import_module", "__import__"):
                found.append((node.lineno, node.args[0].value, guarded))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and ":" in node.value \
                and node.value.split(".", 1)[0] in PACKAGES:            # "package.module:attribute" registries
            module, _, attribute = node.value.partition(":")
            if module.replace(".", "").replace("_", "").isalnum() and attribute.isidentifier():
                found.append((node.lineno, module, guarded))
    return found


def missing_imports(root: Path) -> list[MissingImport]:
    tracked = set(tracked_files(root))
    exported = set(exported_files(root))
    missing: list[MissingImport] = []
    for path in sorted(path for path in exported if path.endswith(".py")):
        tree = ast.parse((root / path).read_text(encoding="utf-8"), filename=path)
        seen: set[str] = set()
        for line, module, guarded in _imported_names(tree, path):
            target = _module_file(root, module, tracked)
            if target is None or target in exported or (target, module) in seen:
                continue
            seen.add(target)
            missing.append(MissingImport(path, line, module, target, guarded))
    return missing
