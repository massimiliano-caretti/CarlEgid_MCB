"""
Shared input / output of the helper scripts that run in the agent's Python (the domain engines in agent_helpers:
astronomy, biology, bioinformatics, chemistry, physics, mathlab, math OCR...). Each of them repeated the same few
pieces; this module is their single, tested version (the engines are moved onto it by the structural phase):

    from carlegid_helper_io import Missing, need, reply, write_new_file, free_path, offline_hub

    reply(MARKER, {"ok": True, "result": ...})      # the one answer line the engine parses (numpy-safe JSON)
    plt = need("matplotlib.pyplot")                 # a library of the agent environment, or Missing("matplotlib")
    path = write_new_file(outputs, "spectrum", ".csv", text)   # never overwrites, never leaves half a file
    offline_hub()                                   # Hugging Face libraries: local cache only (no network)

Rules kept here: an existing file is never replaced (free names stem.ext, stem_2.ext, stem_3.ext ...); a written file
appears whole or not at all (a hidden temporary file in the same folder, then a hard link to the free name, which
fails instead of replacing a file created meanwhile); nothing is downloaded at run time.
"""

from __future__ import annotations

import datetime as _dt
import importlib
import json
import os
import re
import secrets
import sys
from pathlib import PurePath
from typing import Any

STEM_CHARS = 60                                    # characters kept of a requested file name
MAX_FREE_NAMES = 100_000                           # stem_2 ... stem_100000: then the folder is refused
UNSAFE_NAME = re.compile(r"[^\w\-]+")
OFFLINE_VARIABLES = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE")


# --------------------------------------------------------------------------- #
# The answer line
# --------------------------------------------------------------------------- #

def plain(value: Any) -> Any:
    """json.dumps default: NumPy scalars / arrays as Python numbers / lists, paths and dates as text, else str()."""
    item = getattr(value, "item", None)
    if callable(item) and getattr(value, "ndim", None) == 0:
        try:
            return item()
        except (TypeError, ValueError):
            pass
    tolist = getattr(value, "tolist", None)
    if callable(tolist) and getattr(value, "ndim", 0):
        try:
            return tolist()
        except (TypeError, ValueError):
            pass
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def answer_line(marker: str, payload: dict) -> str:
    """
    marker + the payload as ONE line of JSON (json.dumps escapes newlines inside strings). NaN / Infinity are
    written as Python's json does (the engine reads them back with json.loads), as the engines always did.
    """
    return marker + json.dumps(payload, ensure_ascii=False, default=plain)


def reply(marker: str, payload: dict, stream=None) -> None:
    """Prints the answer line the engine parses, flushed (the engine may read it while the process still runs)."""
    print(answer_line(marker, payload), file=stream or sys.stdout, flush=True)


# --------------------------------------------------------------------------- #
# Optional libraries of the agent environment
# --------------------------------------------------------------------------- #

class Missing(Exception):
    """A library of the agent environment is not installed: .module is the name to install (its top package)."""

    def __init__(self, module: str):
        top = str(module or "").split(".")[0]
        super().__init__(top)
        self.module = top


def need(module: str):
    """The imported module, or Missing(its top-level package) when it (or one of its imports) is not installed."""
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        missing = getattr(exc, "name", None) or module
        raise Missing(missing) from None


def failure(exc: BaseException) -> dict:
    """The {"ok": False, ...} answer of an exception (Missing names the module to install)."""
    if isinstance(exc, Missing):
        return {"ok": False, "missing": exc.module, "error": f"{exc.module} is not installed"}
    return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------------- #
# Offline at run time
# --------------------------------------------------------------------------- #

def offline_hub(environ=None) -> None:
    """
    The Hugging Face libraries read only the local cache (no download, no telemetry) unless the caller already chose
    otherwise: a variable already set is kept (a one-time download is the user's decision: HF_HUB_OFFLINE=0).
    Call it before importing transformers / huggingface_hub / datasets: they read the variables on import.
    """
    environ = os.environ if environ is None else environ
    for name in OFFLINE_VARIABLES:
        environ.setdefault(name, "1")
    environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


# --------------------------------------------------------------------------- #
# Files that never overwrite
# --------------------------------------------------------------------------- #

def safe_stem(stem: Any, default: str = "output") -> str:
    """A file-name stem without separators or odd characters, at most STEM_CHARS characters ("" -> default)."""
    cleaned = UNSAFE_NAME.sub("_", str(stem or "")).strip("_")[:STEM_CHARS].strip("_")
    return cleaned or default


def _suffix(suffix: str) -> str:
    suffix = str(suffix or "")
    return suffix if not suffix or suffix.startswith(".") else "." + suffix


def candidate_names(folder: str, stem: Any, suffix: str, default: str = "output"):
    """stem.ext, stem_2.ext, stem_3.ext ... in folder (stem cleaned by safe_stem, suffix with or without the dot)."""
    base, extension = safe_stem(stem, default), _suffix(suffix)
    yield os.path.join(folder, base + extension)
    for number in range(2, MAX_FREE_NAMES + 1):
        yield os.path.join(folder, f"{base}_{number}{extension}")


def free_path(folder: str, stem: Any, suffix: str, default: str = "output") -> str:
    """
    The first name of candidate_names that does not exist (the folder is created). Only a suggestion: another
    process may take the name before it is written; write_new_file / reserve_path cannot lose that race.
    """
    if not folder:
        raise ValueError("no outputs folder")
    os.makedirs(folder, exist_ok=True)
    for candidate in candidate_names(folder, stem, suffix, default):
        if not os.path.lexists(candidate):
            return candidate
    raise FileExistsError(f"no free name for {safe_stem(stem, default)} in {folder}")


def reserve_path(folder: str, stem: Any, suffix: str, default: str = "output") -> str:
    """
    A free name taken for good: an empty file is created there with O_EXCL (no other writer can get it). For a
    library that insists on writing a path itself (matplotlib savefig, h5py...): it then fills the reserved file.
    """
    if not folder:
        raise ValueError("no outputs folder")
    os.makedirs(folder, exist_ok=True)
    for candidate in candidate_names(folder, stem, suffix, default):
        try:
            os.close(os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
            return candidate
        except FileExistsError:
            continue
    raise FileExistsError(f"no free name for {safe_stem(stem, default)} in {folder}")


def _temporary_in(folder: str, suffix: str) -> str:
    while True:
        candidate = os.path.join(folder, f".carlegid_tmp_{secrets.token_hex(6)}{_suffix(suffix)}")
        try:
            os.close(os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
            return candidate
        except FileExistsError:
            continue


def _link_to_free_name(temporary: str, folder: str, stem: Any, suffix: str, default: str) -> str:
    for candidate in candidate_names(folder, stem, suffix, default):
        try:
            os.link(temporary, candidate)               # fails when the name exists: never replaces a file
            return candidate
        except FileExistsError:
            continue
        except OSError:                                 # no hard links on this file system (FAT, some shares)
            if os.path.lexists(candidate):
                continue
            os.rename(temporary, candidate)             # small window: checked just before
            return candidate
    raise FileExistsError(f"no free name for {safe_stem(stem, default)} in {folder}")


def write_new_file(folder: str, stem: Any, suffix: str, data: bytes | str | None = None, *, writer=None,
                   encoding: str = "utf-8", default: str = "output") -> str:
    """
    Writes a NEW file under the first free name and returns its path: data (bytes, or text in `encoding`) or
    writer(temporary_path) for a library that writes a path itself (e.g. lambda p: figure.savefig(p, format="png")).
    The content goes to a hidden temporary file in the same folder first: if writing fails nothing is left behind,
    and the finished file appears under its name in one step.
    """
    if (data is None) == (writer is None):
        raise ValueError("give data or writer (one of them)")
    if not folder:
        raise ValueError("no outputs folder")
    os.makedirs(folder, exist_ok=True)
    temporary = _temporary_in(folder, suffix)
    try:
        if writer is not None:
            writer(temporary)
        else:
            with open(temporary, "wb") as handle:
                handle.write(data.encode(encoding) if isinstance(data, str) else bytes(data))
        return _link_to_free_name(temporary, folder, stem, suffix, default)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


__all__ = ["Missing", "OFFLINE_VARIABLES", "answer_line", "candidate_names", "failure", "free_path", "need",
           "offline_hub", "plain", "reply", "reserve_path", "safe_stem", "write_new_file"]
