"""
The model file scan (UNS-23): what a model file or folder would do when a library loads it, judged from its bytes
only. Nothing is loaded, unpickled, imported or run; every file is opened read-only.

  scan_file(path)    one file, by its content first (the extension can lie: a CTranslate2 model.bin is no pickle):
                       safetensors  the JSON header is read and checked: tensors only, safe whatever its source
                       gguf         the magic and version: tensors and metadata only, safe
                       zip          a PyTorch / NumPy archive: every pickle member (data.pkl, *.pkl) gets the opcode
                                    scan of pickle_scan.py, every .npy member its object-dtype check
                       pickle       a raw pickle stream (legacy torch, joblib, .pkl): the opcode scan
                       npy          a NumPy array: an object dtype means a pickle follows, scanned
                       keras / h5   Lambda layers can carry Python code: "review" (a .keras config naming a Lambda
                                    layer says so)
                       code         .py, shell scripts and native libraries: "review", listed
                       other        configuration, tokenizer and text files: "info"
  scan_folder(path)  every file of a folder (bounded: MAX_FILES; a linked file is scanned where it points, a link
                     leaving the folder is listed, a linked folder outside is never entered),
                     the worst verdict, the pickle-format files flagged ("prefer safetensors"), and the custom code
                     the configuration asks for (auto_map of config.json / tokenizer_config.json and the .py files)

Verdicts: safe < info < review < dangerous. A file whose (size, modification time) did not change is not read again
(an in-memory cache of the last results).
"""

from __future__ import annotations

import ast
import json
import os
import struct
import time
import zipfile
from pathlib import Path
from typing import Any

from engine.security.model_scan import pickle_scan

MAX_FILES = 5000
MAX_CONFIG_BYTES = 4 * 1024 * 1024
MAX_SAFETENSORS_HEADER = 100 * 1024 * 1024
ORDER = {"safe": 0, "info": 1, "review": 2, "dangerous": 3}
PICKLE_SUFFIXES = (".bin", ".pt", ".pth", ".ckpt", ".pkl", ".pickle", ".joblib", ".npy", ".npz", ".mar", ".tar")
CODE_SUFFIXES = (".py", ".pyc", ".sh", ".bash", ".ps1", ".bat", ".cmd", ".so", ".dll", ".dylib", ".exe", ".js")
KERAS_SUFFIXES = (".keras", ".h5", ".hdf5")
CONFIG_NAMES = ("config.json", "tokenizer_config.json", "preprocessor_config.json", "processor_config.json")
_cache: dict[tuple[str, int, int], dict] = {}
CACHE_SIZE = 4096


def worst(verdicts) -> str:
    return max(verdicts, key=ORDER.__getitem__, default="safe")


def dangerous_globals(row: dict) -> list[str]:
    """The dangerous globals one file row names (an archive's members or a raw pickle's)."""
    return list(row.get("dangerous") or (row.get("scan") or {}).get("dangerous") or [])


# --------------------------------------------------------------------------- #
# One file
# --------------------------------------------------------------------------- #

def _result(path: Path, size: int, kind: str, verdict: str, note: str, **extra: Any) -> dict:
    return {"name": path.name, "size": size, "format": kind, "verdict": verdict, "note": note,
            "pickle_format": kind in ("pickle", "torch_zip", "npy_object") or
            (kind == "zip" and bool(extra.get("pickles"))), **extra}


def _safetensors(path: Path, size: int, handle) -> dict:
    head = handle.read(8)
    (length,) = struct.unpack("<Q", head) if len(head) == 8 else (0,)
    if not 0 < length <= min(MAX_SAFETENSORS_HEADER, size - 8):
        return _result(path, size, "safetensors", "review", "the header length is not valid: not a safetensors file")
    try:
        header = json.loads(handle.read(length).decode("utf-8"))
        tensors = len([key for key in header if key != "__metadata__"]) if isinstance(header, dict) else -1
    except (UnicodeDecodeError, ValueError):
        tensors = -1
    if tensors < 0:
        return _result(path, size, "safetensors", "review", "the header is not valid JSON: not a safetensors file")
    return _result(path, size, "safetensors", "safe", "tensors only: no code can run when it loads", tensors=tensors)


def _npy_header(handle) -> dict | None:
    """The header dict of a .npy stream positioned after its 6-byte magic (None when it cannot be read)."""
    version = handle.read(2)
    if len(version) < 2:
        return None
    width = 2 if version[0] == 1 else 4
    raw = handle.read(width)
    if len(raw) < width:
        return None
    length = struct.unpack("<H" if width == 2 else "<I", raw)[0]
    try:
        header = ast.literal_eval(handle.read(min(length, 65536)).decode("latin-1"))
    except (ValueError, SyntaxError):
        return None
    return header if isinstance(header, dict) else None


def _npy_object(header: dict | None) -> bool:
    return header is None or "O" in str(header.get("descr", ""))


def _zip(path: Path, size: int) -> dict:
    reports, members, notes = [], 0, []
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            members = len(names)
            if path.suffix.lower() == ".keras" and "config.json" in names:
                text = archive.read("config.json")[:MAX_CONFIG_BYTES].decode("utf-8", "replace")
                lambda_layer = '"Lambda"' in text or "'Lambda'" in text
                return _result(path, size, "keras", "review" if lambda_layer else "info",
                               "a Keras Lambda layer holds Python code" if lambda_layer
                               else "a Keras model without Lambda layers")
            for name in names:
                lower = name.lower()
                if lower.endswith((".pkl", ".pickle")):
                    with archive.open(name) as member:
                        reports.append(pickle_scan.scan_stream(member, lenient=True))
                elif lower.endswith(".npy"):
                    with archive.open(name) as member:
                        if member.read(6) == b"\x93NUMPY" and _npy_object(_npy_header(member)):
                            notes.append(f"{name}: an object array (a pickle)")
                            reports.append(pickle_scan.scan_stream(member, lenient=True))
    except (zipfile.BadZipFile, OSError, KeyError) as exc:
        return _result(path, size, "zip", "review", f"the archive cannot be read: {exc}")
    found = sorted({g for report in reports for g in report.dangerous})
    unknown = sorted({g for report in reports for g in report.review})
    kind = "torch_zip" if any(name.endswith("data.pkl") for name in names) else "zip"
    verdict = pickle_scan.worst(reports) if reports else "info"
    note = ("pickle data that runs code when loaded: " + ", ".join(found[:8]) if found else
            "pickle data with classes outside the tensor allowlist: " + ", ".join(unknown[:8]) if unknown else
            "pickle data with tensors and containers only (still a pickle format: prefer safetensors)" if reports
            else "an archive without pickle data")
    return _result(path, size, kind, verdict, note, members=members, pickles=len(reports), dangerous=found,
                   review=unknown, notes=notes[:20])


def _pickle(path: Path, size: int, kind: str = "pickle") -> dict:
    with path.open("rb") as handle:
        if kind == "npy_object":
            handle.read(6)
            _npy_header(handle)
        report = pickle_scan.scan_stream(handle, lenient=kind == "pickle")
    if report.pickles == 0:
        return _result(path, size, "binary", "info", "not a pickle: a binary file no pickle loader reads"
                       + (f" ({report.error})" if report.error else ""))
    note = ("pickle data that runs code when loaded: " + ", ".join(report.dangerous[:8]) if report.dangerous else
            "pickle data with classes outside the tensor allowlist: " + ", ".join(report.review[:8])
            if report.review else "pickle data with tensors and containers only (prefer safetensors)")
    return _result(path, size, kind, report.verdict, note, scan=report.to_dict())


def _scan(path: Path, size: int) -> dict:
    suffix = path.suffix.lower()
    with path.open("rb") as handle:
        head = handle.read(8)
        handle.seek(0)
        if suffix == ".safetensors":
            return _safetensors(path, size, handle)
        if head[:4] == b"GGUF":
            return _result(path, size, "gguf", "safe", "tensors and metadata only: no code can run when it loads")
        if head[:6] == b"\x93NUMPY":
            handle.read(6)
            if not _npy_object(_npy_header(handle)):
                return _result(path, size, "npy", "safe", "a plain NumPy array (no pickle)")
            kind = "npy_object"
        elif head[:4] == b"PK\x03\x04":
            kind = "zip"
        elif head[:1] == bytes([pickle_scan.PROTOCOL_OPCODE]) or suffix in (".pkl", ".pickle", ".joblib"):
            kind = "pickle"
        elif head[:8] == b"\x89HDF\r\n\x1a\n" or suffix in KERAS_SUFFIXES:
            return _result(path, size, "keras", "review", "HDF5 / Keras: a Lambda layer can hold Python code")
        else:
            kind = ""
    if kind == "zip":
        return _zip(path, size)
    if kind:
        return _pickle(path, size, kind)
    if suffix in CODE_SUFFIXES:
        return _result(path, size, "code", "review", "program code: it runs only if something executes it")
    if suffix == ".onnx":
        return _result(path, size, "onnx", "safe", "an ONNX graph: operators, no Python code")
    if suffix in PICKLE_SUFFIXES:
        return _result(path, size, "binary", "info", "not a pickle: a binary file no pickle loader reads")
    return _result(path, size, "other", "info", "configuration, tokenizer or text")


def scan_file(path: str | os.PathLike) -> dict:
    """One file (see the module docstring), cached by its size and modification time."""
    file = Path(path)
    try:
        stat = file.stat()
    except OSError as exc:
        return {"name": file.name, "size": 0, "format": "missing", "verdict": "review", "note": str(exc),
                "pickle_format": False}
    key = (str(file.resolve()), stat.st_size, stat.st_mtime_ns)
    if key in _cache:
        return dict(_cache[key])
    try:
        result = _scan(file, stat.st_size)
    except OSError as exc:
        result = _result(file, stat.st_size, "unreadable", "review", f"not readable: {exc}")
    if len(_cache) >= CACHE_SIZE:
        _cache.clear()
    _cache[key] = result
    return dict(result)


# --------------------------------------------------------------------------- #
# Custom code asked by the configuration
# --------------------------------------------------------------------------- #

def _auto_maps(value: Any, found: dict[str, str], prefix: str = "") -> None:
    if isinstance(value, dict):
        for key, inner in value.items():
            if key == "auto_map" and isinstance(inner, dict):
                for target, reference in inner.items():
                    found[f"{prefix}{target}"] = json.dumps(reference) if not isinstance(reference, str) else reference
            else:
                _auto_maps(inner, found, f"{prefix}{key}." if key in ("text_config", "vision_config") else prefix)


def custom_code(folder: Path, names: list[str]) -> dict:
    """auto_map entries of the configuration files and the Python files of the folder."""
    entries: dict[str, str] = {}
    for name in CONFIG_NAMES:
        file = folder / name
        try:
            if file.is_file() and file.stat().st_size <= MAX_CONFIG_BYTES:
                _auto_maps(json.loads(file.read_text(encoding="utf-8")), entries)
        except (OSError, ValueError):
            continue
    python = sorted(name for name in names if name.endswith(".py"))
    return {"auto_map": entries, "python_files": python, "needed": bool(entries)}


# --------------------------------------------------------------------------- #
# A folder
# --------------------------------------------------------------------------- #

def _files(folder: Path) -> tuple[list[Path], list[str], bool]:
    """(the files, the links pointing outside the folder, truncated?), breadth first. A linked file is scanned where
    it points (read-only); a linked folder outside is listed, never entered (no loops, no walk of the disk)."""
    root = folder.resolve()
    found, outside, queue, seen = [], [], [folder], {root}
    while queue and len(found) < MAX_FILES:
        current = queue.pop(0)
        try:
            entries = sorted(os.scandir(current), key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in entries:
            path = Path(entry.path)
            if entry.name == ".git" or entry.name.endswith(".part"):
                continue
            leaves = False
            if entry.is_symlink():
                real = path.resolve()
                leaves = real != root and root not in real.parents
                if leaves:
                    outside.append(str(path.relative_to(folder)))
            if entry.is_dir():
                real = path.resolve()
                if not leaves and real not in seen:
                    seen.add(real)
                    queue.append(path)
            elif entry.is_file():
                found.append(path)
                if len(found) >= MAX_FILES:
                    break
    return found, outside, bool(queue) or len(found) >= MAX_FILES


def scan_folder(path: str | os.PathLike) -> dict:
    """Every file of the folder (a file path: that file alone), the verdicts and the custom code (see the docstring)."""
    started = time.perf_counter()
    target = Path(path).expanduser()
    if target.is_file():
        files, outside, truncated, folder = [target], [], False, target.parent
    elif target.is_dir():
        folder = target
        files, outside, truncated = _files(target)
    else:
        raise FileNotFoundError(f"{target}: no such file or folder")
    rows = []
    for file in files:
        row = scan_file(file)
        row["name"] = str(file.relative_to(folder)) if file != target else file.name
        rows.append(row)
    code = custom_code(folder, [row["name"] for row in rows]) if target.is_dir() else \
        {"auto_map": {}, "python_files": [], "needed": False}
    verdicts = [row["verdict"] for row in rows]
    counts = {verdict: sum(row["verdict"] == verdict for row in rows) for verdict in ORDER}
    return {"path": str(target), "verdict": worst(verdicts), "counts": counts, "files": rows,
            "flagged": [row["name"] for row in rows if row.get("pickle_format")],
            "dangerous": [row["name"] for row in rows if row["verdict"] == "dangerous"],
            "links_outside": outside, "truncated": truncated, "custom_code": code,
            "bytes": sum(row["size"] for row in rows), "seconds": round(time.perf_counter() - started, 3)}
