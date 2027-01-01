"""
Imports by installed name: a file that imports a package of the same project the way its users do.

In a monorepo or a src/ layout "from geo_core.distance import haversine" is packages/geo_core/geo_core/distance.py: the
module path is not a path from the project root, so the plain resolution of scope_check.py finds nothing and the caller of a
changed package looks unrelated to it (audit 2026-12-25: the final gate asked to restore the tests the request wanted).

  imports_installed(root, facts, target)   the facts of a file import `target`, a project file, by its installed name:
      Python   the module path ends the file's path (geo_core/distance.py), or the package itself is imported and the file
               is a module directly in it (its __init__ may re-export it)
      JS / TS  the name in the nearest package.json ("@shop/money", "@shop/money/format")
      Go       the import path ends with the file's folder
      Rust     the crate name in the nearest Cargo.toml ("-" is "_")
      Java     the class path ends the file's path

Read only: the facts of the extractors and at most one small manifest per target (cached by the caller's process while the
file does not change). Never raises: an unreadable manifest is no name.
"""

from __future__ import annotations

import json
import re
import sys
from functools import lru_cache
from pathlib import Path, PurePosixPath

JS_LANGUAGES = frozenset({"javascript", "typescript", "tsx", "jsx"})
JS_SUFFIXES = frozenset({".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"})
CARGO_NAME = re.compile(r"^\[package\][^\[]*?^name\s*=\s*[\"']([\w-]+)[\"']", re.M | re.S)
MAX_MANIFEST_BYTES = 200_000


def imports_installed(root: Path, facts, target: str) -> bool:
    """One of the file's imports names `target` (project-relative path) by its installed name."""
    suffix = PurePosixPath(target).suffix.lower()
    if suffix in (".py", ".pyi"):
        return facts.language == "python" and any(_python(item, target) for item in facts.imports)
    if suffix in JS_SUFFIXES:
        name = _manifest_name(root, target, "package.json") if any(
            not item.module.startswith(".") for item in facts.imports) else ""
        return bool(name) and any(item.module == name or item.module.startswith(f"{name}/") for item in facts.imports)
    if suffix == ".go":
        folder = PurePosixPath(target).parent.as_posix()
        return folder != "." and any(_go(item.module, folder) for item in facts.imports)
    if suffix == ".rs":
        name = _manifest_name(root, target, "Cargo.toml").replace("-", "_")
        return bool(name) and any(item.module.split("::", 1)[0] == name for item in facts.imports)
    if suffix == ".java":
        stem = "/" + target.removesuffix(".java")
        return any(stem.endswith("/" + "/".join([*item.module.split("."), name]))
                   for item in facts.imports for name in item.names if "." in item.module)
    return False


def _go(module: str, folder: str) -> bool:
    """An import path of a module ("example.com/shop/money"; the standard library has no dot in its first element)."""
    host, _, rest = module.partition("/")
    return bool(rest) and "." in host and (module.endswith(f"/{folder}")
                                           or folder.endswith("/" + module.rsplit("/", 1)[-1]))    # go.work: its own go.mod


def _python(item, target: str) -> bool:
    if item.level or not item.module:
        return False                                      # a relative import is a path: resolved by scope_check.py
    module = item.module.replace(".", "/")
    if "/" not in module and module in sys.stdlib_module_names:
        return False                                      # "import json" is not the project's utils/json.py
    path = "/" + target.rsplit(".", 1)[0].removesuffix("/__init__")
    if path.endswith(f"/{module}") or any(path.endswith(f"/{module}/{name}") for name in item.names):
        return True
    return path.rsplit("/", 1)[0].endswith(f"/{module}")  # the package itself: its __init__ may re-export the file


def _manifest_name(root: Path, target: str, manifest: str) -> str:
    """The package name in the nearest manifest above the file, inside the project ("" without one)."""
    folder = PurePosixPath(target).parent
    for parent in (folder, *folder.parents):
        path = root / parent / manifest
        try:
            state = path.stat()
        except OSError:
            continue
        return _read_name(str(path), state.st_mtime_ns, state.st_size)
    return ""


@lru_cache(maxsize=256)
def _read_name(path: str, _changed: int, size: int) -> str:
    if size > MAX_MANIFEST_BYTES:
        return ""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        if path.endswith(".json"):
            data = json.loads(text)
            return str(data.get("name") or "") if isinstance(data, dict) else ""
    except (OSError, ValueError):
        return ""
    found = CARGO_NAME.search(text)
    return found.group(1) if found else ""


__all__ = ["imports_installed"]
