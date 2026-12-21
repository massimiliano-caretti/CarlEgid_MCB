"""
Where carlegid_native is found and loaded: the optional native ports of engine/core/ports.py (Rust with PyO3, source
in native/carlegid_native/, docs/NATIVE.md). scripts/install/build_native.py builds it into the per-user folder
(never into the repository or a shared Python environment); without it every port keeps its Python reference and
nothing else changes.

  default_path()   where the build puts it: ~/.local/share/carlegid/native/carlegid_native.abi3.so (XDG_DATA_HOME)
  library_path()   the library when it is there (CARLEGID_NATIVE_LIB overrides the place), else None
  load()           the module, loaded once; ImportError when it is not built, does not load, or was built for another
                   API (an older source: its functions may not return what today's references do)
  status()         {"built", "path", "api_ok", "current"}: current = built from the source now in native/
  source_hash()    SHA-256 over Cargo.toml, Cargo.lock and src/ (the build and the check use the same function)

Standard library only: the build script imports it before anything else.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import sys
import threading
from pathlib import Path
from types import ModuleType

MODULE = "carlegid_native"
API = 1                                    # native/carlegid_native/src/lib.rs API: raised with every contract change
ENV_LIBRARY = "CARLEGID_NATIVE_LIB"
FILE_NAME = f"{MODULE}.abi3.so"
INFO_NAME = f"{MODULE}.build.json"
CRATE = Path(__file__).resolve().parents[2] / "native" / "carlegid_native"

_loaded: ModuleType | None = None
_LOCK = threading.Lock()                   # the echo guard's worker thread and the loop may ask at once


def default_path() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "carlegid" / "native" / FILE_NAME


def library_path() -> Path | None:
    path = Path(os.environ.get(ENV_LIBRARY) or default_path())
    return path if path.is_file() else None


def info_path(library: Path | None = None) -> Path:
    return (library or default_path()).with_name(INFO_NAME)


def load() -> ModuleType:
    if _loaded is not None:
        return _loaded
    with _LOCK:
        return _loaded if _loaded is not None else _load()


def _load() -> ModuleType:
    global _loaded
    path = library_path()
    if path is None:
        raise ImportError(f"{MODULE} is not built (python scripts/install/build_native.py)")
    if sys.byteorder != "little":
        raise ImportError(f"{MODULE} packs its data little-endian")
    try:
        loader = importlib.machinery.ExtensionFileLoader(MODULE, str(path))
        spec = importlib.util.spec_from_file_location(MODULE, path, loader=loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
    except Exception as exc:                       # a broken or foreign file: the references stay
        raise ImportError(f"{MODULE} at {path} does not load: {exc}") from exc
    if getattr(module, "API", None) != API:
        raise ImportError(f"{MODULE} at {path} has API {getattr(module, 'API', None)}, the engine needs {API}: "
                          "build it again")
    _loaded = module
    return module


def source_hash(crate: Path = CRATE) -> str:
    digest = hashlib.sha256()
    for path in [crate / "Cargo.toml", crate / "Cargo.lock", *sorted((crate / "src").rglob("*.rs"))]:
        if path.is_file():
            digest.update(str(path.relative_to(crate)).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def status() -> dict:
    path = library_path()
    if path is None:
        return {"built": False, "path": str(default_path())}
    try:
        load()
        api_ok = True
    except ImportError:
        api_ok = False
    try:
        info = json.loads(info_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    current = not CRATE.is_dir() or info.get("source_sha256") == source_hash()
    return {"built": True, "path": str(path), "api_ok": api_ok, "current": current}


__all__ = ["API", "ENV_LIBRARY", "default_path", "info_path", "library_path", "load", "source_hash", "status"]
