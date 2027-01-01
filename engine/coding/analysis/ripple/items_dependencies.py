"""Ripple items: dependencies declared vs imported."""

from __future__ import annotations

import json
import re
import sys

from engine.core.i18n import msg

from engine.coding.analysis.ripple.model import DEPENDENCIES, JS_SUFFIXES, RippleItem, _suffix
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.analysis.ripple.model import Repo
    from engine.coding.analysis.ripple.surface import TurnSurface


NODE_BUILTINS = {
    "assert", "buffer", "child_process", "cluster", "crypto", "dgram", "dns", "events", "fs", "http", "http2", "https",
    "module", "net", "os", "path", "perf_hooks", "process", "querystring", "readline", "stream", "string_decoder",
    "timers", "tls", "tty", "url", "util", "v8", "vm", "worker_threads", "zlib", "async_hooks", "inspector",
}
# Import name -> distribution name (where they differ); everything else is compared normalised
IMPORT_ALIASES = {
    "yaml": "pyyaml", "pil": "pillow", "cv2": "opencv-python", "sklearn": "scikit-learn", "skimage": "scikit-image",
    "bs4": "beautifulsoup4", "dateutil": "python-dateutil", "dotenv": "python-dotenv", "jwt": "pyjwt",
    "attr": "attrs", "crypto": "pycryptodome", "magic": "python-magic", "serial": "pyserial", "usb": "pyusb",
    "docx": "python-docx", "pptx": "python-pptx", "fitz": "pymupdf", "zmq": "pyzmq", "git": "gitpython",
    "multipart": "python-multipart", "jose": "python-jose", "telegram": "python-telegram-bot", "mpl_toolkits": "matplotlib",
    "google": "protobuf", "win32api": "pywin32", "win32con": "pywin32", "ldap": "python-ldap", "slugify": "python-slugify",
    "markdown": "markdown", "sentencepiece": "sentencepiece", "faiss": "faiss-cpu", "llama_cpp": "llama-cpp-python",
    "OpenSSL": "pyopenssl", "dns": "dnspython", "websocket": "websocket-client", "psycopg2": "psycopg2-binary",
}
STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower().strip()


def declared_python(repo: Repo) -> tuple[set[str], list[str]] | None:
    """Declared Python distributions (normalised) and the manifests, or None when the project has none."""
    manifests, names = [], set()
    for rel in repo.files:
        name = rel.split("/")[-1]
        lower = name.lower()
        if (lower.startswith("requirements") and lower.endswith((".txt", ".in"))) or "/requirements/" in f"/{rel}" and lower.endswith(".txt"):
            manifests.append(rel)
            for line in (repo.text(rel) or "").splitlines():
                line = line.split("#", 1)[0].strip()
                if line and not line.startswith("-"):
                    match = re.match(r"([A-Za-z0-9][\w.-]*)", line)
                    if match:
                        names.add(_normalize(match.group(1)))
        elif lower in ("pyproject.toml", "setup.cfg", "setup.py", "pipfile", "environment.yml", "environment.yaml") and "/" not in rel:
            manifests.append(rel)
            text = repo.text(rel) or ""
            for match in re.finditer(r"""["']?([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*(?:[<>=!~;]|["',\n]|$)""", text):
                names.add(_normalize(match.group(1)))
    return (names, manifests) if manifests else None


def declared_js(repo: Repo) -> set[str] | None:
    if "package.json" not in repo.files:
        return None
    try:
        data = json.loads(repo.text("package.json") or "{}")
    except ValueError:
        return None
    names: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        names |= set((data.get(key) or {}).keys())
    if data.get("name"):
        names.add(data["name"])
    return names


def _local_python_module(repo: Repo, module: str) -> bool:
    for rel in repo.files:
        parts = rel.split("/")
        if parts[-1] == f"{module}.py" or (len(parts) >= 2 and parts[-2] == module and parts[-1] == "__init__.py"):
            return True
        if module in parts[:-1] and _suffix(rel) == ".py":
            return True
    return (repo.root / module).is_dir() or (repo.root / f"{module}.py").exists()


def _imported_elsewhere(repo: Repo, module: str, python: bool) -> bool:
    """Already used by a file the turn did not change: not a new dependency of the project."""
    pattern = (re.compile(rf"^\s*(import|from)\s+{re.escape(module)}\b", re.MULTILINE) if python
               else re.compile(rf"""(from\s+|require\(\s*|import\(\s*|import\s+)["']{re.escape(module)}(/[^"']*)?["']"""))
    suffixes = {".py"} if python else JS_SUFFIXES
    for rel in repo.files:
        if _suffix(rel) in suffixes and rel not in repo.changes and pattern.search(repo.text(rel) or ""):
            return True
    return False


def _python_declared(module: str, declared: set[str]) -> bool:
    candidates = {_normalize(module), _normalize(IMPORT_ALIASES.get(module, IMPORT_ALIASES.get(module.lower(), module)))}
    candidates |= {f"python-{c}" for c in list(candidates)} | {f"py{c}" for c in list(candidates)} | {f"{c}-python" for c in list(candidates)}
    return bool(candidates & declared) or any(d.split("[")[0] in candidates for d in declared)


def _dependency_items(repo: Repo, surface: TurnSurface) -> list[RippleItem]:
    if not surface.added_imports:
        return []
    python = declared_python(repo)
    js = declared_js(repo)
    items: list[RippleItem] = []
    for module, (rel, optional) in sorted(surface.added_imports.items()):
        if _suffix(rel) == ".py":
            if python is None or module in STDLIB or module.startswith("_") or _local_python_module(repo, module):
                continue
            declared, manifests = python
            if _python_declared(module, declared) or _imported_elsewhere(repo, module, True):
                continue
            items.append(RippleItem(DEPENDENCIES, module, msg("New import {name} is not declared in {file}",
                                                              name=module, file=manifests[0]), [manifests[0], rel],
                                    blocking=not optional))
        else:
            if js is None or module in NODE_BUILTINS or module in js or _imported_elsewhere(repo, module, False):
                continue
            items.append(RippleItem(DEPENDENCIES, module, msg("New import {name} is not declared in {file}",
                                                              name=module, file="package.json"), ["package.json", rel],
                                    blocking=True))
    return items
