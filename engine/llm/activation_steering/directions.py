"""
Direction files of the directional steering, compatible with ds4 (antirez/ds4, dir-steering).

A direction file holds one hidden-width vector per decoder layer (shape n_layers x hidden). Formats:
  .f32          flat little-endian float32, row-major, no header (ds4's format; also any other suffix)
  .npy          a 2-D NumPy array (float16 / float32 / float64), read without pickle
  .safetensors  the tensor "directions" or "direction", else the only 2-D tensor (F32, F16, BF16, F64)
This module is torch-free and numpy-free: the engine validates files with it, the worker turns the
rows into tensors. The builder always writes .f32.
"""

from __future__ import annotations

import array
import ast
import json
import math
import struct
import sys
from pathlib import Path
from typing import NamedTuple

FLOAT_BYTES = 4
FORMAT = "ds4-directional-steering-v1"
SUFFIXES = (".f32", ".npy", ".safetensors")
NPY_DTYPES = {"f2": "f2", "f4": "f4", "f8": "f8"}
SAFETENSORS_DTYPES = {"F16": "f2", "F32": "f4", "F64": "f8", "BF16": "bf16"}
ITEM_BYTES = {"f2": 2, "f4": 4, "f8": 8, "bf16": 2}
MAX_HEADER_BYTES = 100 * 1024 * 1024


class DirectionFileError(ValueError):
    """The direction file does not match the model (size, shape) or cannot be read."""


class _Matrix(NamedTuple):
    rows: int
    cols: int
    offset: int                 # first byte of the values
    dtype: str                  # f2 | f4 | f8 | bf16
    big_endian: bool = False
    fortran: bool = False       # column-major (.npy fortran_order)


def expected_bytes(n_layers: int, hidden: int) -> int:
    return int(n_layers) * int(hidden) * FLOAT_BYTES


def _is_raw(path: Path) -> bool:
    return path.suffix.lower() not in (".npy", ".safetensors")


def _npy_layout(path: Path, handle, size: int) -> _Matrix:
    if handle.read(6) != b"\x93NUMPY":
        raise DirectionFileError(f"{path.name}: not a .npy file")
    version = handle.read(2)
    length_bytes = 2 if version[:1] == b"\x01" else 4
    try:
        (length,) = struct.unpack("<H" if length_bytes == 2 else "<I", handle.read(length_bytes))
    except struct.error as exc:
        raise DirectionFileError(f"{path.name}: truncated .npy header") from exc
    if length > min(size, MAX_HEADER_BYTES):           # a hostile length would be read whole into memory
        raise DirectionFileError(f"{path.name}: .npy header length out of range")
    try:
        header = ast.literal_eval(handle.read(length).decode("latin1"))      # a dict literal: never unpickled
        descr, fortran, shape = header["descr"], bool(header["fortran_order"]), tuple(header["shape"])
    except (ValueError, SyntaxError, KeyError, TypeError) as exc:
        raise DirectionFileError(f"{path.name}: unreadable .npy header ({exc})") from exc
    if not isinstance(descr, str) or descr[1:] not in NPY_DTYPES or descr[0] not in "<>=|":
        raise DirectionFileError(f"{path.name}: unsupported .npy dtype {descr!r} (use float16, float32 or float64)")
    if len(shape) != 2:
        raise DirectionFileError(f"{path.name}: the array has shape {shape}, a 2-D array [layers, hidden] is needed")
    big = descr[0] == ">" or (descr[0] == "=" and sys.byteorder == "big")
    layout = _Matrix(int(shape[0]), int(shape[1]), 6 + 2 + length_bytes + length, NPY_DTYPES[descr[1:]], big, fortran)
    if size != layout.offset + layout.rows * layout.cols * ITEM_BYTES[layout.dtype]:
        raise DirectionFileError(f"{path.name}: the .npy file is truncated or has extra data")
    return layout


def _safetensors_layout(path: Path, handle, size: int) -> _Matrix:
    try:
        (length,) = struct.unpack("<Q", handle.read(8))
        if length > min(size - 8, MAX_HEADER_BYTES):
            raise ValueError("header length out of range")
        header = json.loads(handle.read(length).decode("utf-8"))
    except (struct.error, ValueError, UnicodeDecodeError) as exc:
        raise DirectionFileError(f"{path.name}: not a .safetensors file ({exc})") from exc
    tensors = {k: v for k, v in header.items() if k != "__metadata__" and isinstance(v, dict)}
    name = next((n for n in ("directions", "direction") if n in tensors), None)
    if name is None:
        matrices = [n for n, v in tensors.items() if len(v.get("shape") or []) == 2]
        if len(matrices) != 1:
            raise DirectionFileError(f"{path.name}: no tensor named 'directions' and {len(matrices)} 2-D tensors "
                                     f"({', '.join(sorted(tensors)) or 'none'}): name the tensor 'directions'")
        name = matrices[0]
    info = tensors[name]
    shape, dtype = list(info.get("shape") or []), info.get("dtype")
    if dtype not in SAFETENSORS_DTYPES:
        raise DirectionFileError(f"{path.name}: tensor {name!r} has dtype {dtype}, supported: F32, F16, BF16, F64")
    if len(shape) != 2:
        raise DirectionFileError(f"{path.name}: tensor {name!r} has shape {shape}, a 2-D [layers, hidden] is needed")
    begin, end = (int(x) for x in info.get("data_offsets") or (0, -1))
    layout = _Matrix(int(shape[0]), int(shape[1]), 8 + length + begin, SAFETENSORS_DTYPES[dtype])
    if end - begin != layout.rows * layout.cols * ITEM_BYTES[layout.dtype] or 8 + length + end > size or begin < 0:
        raise DirectionFileError(f"{path.name}: tensor {name!r} has inconsistent data offsets")
    return layout


def _layout(path: Path) -> _Matrix:
    """Shape and storage of a .npy / .safetensors file, from its header only."""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if path.suffix.lower() == ".npy":
                return _npy_layout(path, handle, size)
            return _safetensors_layout(path, handle, size)
    except OSError as exc:
        raise DirectionFileError(f"cannot read the direction file {path}: {exc}") from exc


def check_size(path: str | Path, n_layers: int, hidden: int) -> None:
    """Raises DirectionFileError unless the file holds exactly n_layers x hidden values (any supported format)."""
    path = Path(path)
    if not _is_raw(path):
        layout = _layout(path)
        if (layout.rows, layout.cols) != (int(n_layers), int(hidden)):
            raise DirectionFileError(
                f"{path.name}: shape {layout.rows} x {layout.cols} but the model needs {n_layers} x {hidden}: "
                f"the file was built for another model")
        return
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise DirectionFileError(f"cannot read the direction file {path}: {exc}") from exc
    expected = expected_bytes(n_layers, hidden)
    if size != expected:
        rows = size / (hidden * FLOAT_BYTES) if hidden else 0
        raise DirectionFileError(
            f"{path.name}: {size} bytes ({rows:g} rows of {hidden}) but the model needs {n_layers} x {hidden} "
            f"float32 = {expected} bytes: the file was built for another model")


def _decode(data: bytes, dtype: str, big_endian: bool) -> list[float]:
    count = len(data) // ITEM_BYTES[dtype]
    if dtype == "f2":
        return list(struct.unpack(f"{'>' if big_endian else '<'}{count}e", data))
    if dtype == "bf16":                       # the upper half of a float32: shift the 16 bits into place
        halves = array.array("H", data)
        if sys.byteorder != "little":
            halves.byteswap()
        return list(array.array("f", array.array("I", (h << 16 for h in halves)).tobytes()))
    values = array.array("f" if dtype == "f4" else "d", data)
    if (sys.byteorder == "big") != big_endian:
        values.byteswap()
    return list(values)


def normalize(row: list[float]) -> list[float]:
    """Unit vector (a zero vector stays zero: it means 'no steering' on that layer)."""
    norm = math.sqrt(sum(x * x for x in row))
    if norm <= 0.0 or not math.isfinite(norm):
        return [0.0] * len(row)
    return [x / norm for x in row]


def read_rows(path: str | Path, n_layers: int, hidden: int, renormalize: bool = True) -> list[list[float]]:
    """The rows of a validated file (any supported format) as float32-range Python floats, re-normalized per layer."""
    check_size(path, n_layers, hidden)
    path = Path(path)
    if _is_raw(path):
        data = array.array("f")
        with path.open("rb") as handle:
            data.fromfile(handle, n_layers * hidden)
        if sys.byteorder != "little":
            data.byteswap()
    else:
        layout = _layout(path)
        with path.open("rb") as handle:
            handle.seek(layout.offset)
            raw = handle.read(n_layers * hidden * ITEM_BYTES[layout.dtype])
        data = _decode(raw, layout.dtype, layout.big_endian)
        if layout.fortran:                     # column-major on disk: element (r, c) at c * rows + r
            data = [data[c * n_layers + r] for r in range(n_layers) for c in range(hidden)]
    rows = [list(data[i * hidden:(i + 1) * hidden]) for i in range(n_layers)]
    if any(not math.isfinite(x) for row in rows for x in row):
        raise DirectionFileError(f"{path.name}: the file contains NaN or infinite values")
    return [normalize(row) for row in rows] if renormalize else rows


def write_rows(path: str | Path, rows: list[list[float]], metadata: dict | None = None) -> Path:
    """Writes the rows as a flat little-endian float32 file (+ optional JSON metadata next to it)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    flat = array.array("f")
    for row in rows:
        flat.extend(float(x) for x in row)
    if sys.byteorder != "little":
        flat.byteswap()
    with path.open("wb") as handle:
        flat.tofile(handle)
    if metadata is not None:
        shape = [len(rows), len(rows[0]) if rows else 0]
        path.with_suffix(".json").write_text(json.dumps({"format": FORMAT, "shape": shape, **metadata}, indent=2),
                                             encoding="utf-8")
    return path


def read_metadata(path: str | Path) -> dict:
    """The JSON written next to a direction file by the builder ({} if missing)."""
    try:
        return json.loads(Path(path).with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# Layer selection
# ---------------------------------------------------------------------------

MAX_LAYER_INDEX = 10_000          # no model has this many decoder layers (a huge range would fill the memory)


class LayerSpecError(ValueError):
    """The layer selection cannot be read or names layers the model does not have."""


def parse_layers(spec: str | None, n_layers: int | None = None) -> list[int] | None:
    """
    "all" / "" -> None (every layer); "8-20,24" -> [8, ..., 20, 24] (0-based, ranges inclusive).
    With n_layers the indices are checked against the model (without it only the syntax is checked).
    """
    text = str(spec or "").strip().lower()
    if text in ("", "all"):
        return None
    selected: set[int] = set()
    for part in text.replace(" ", "").split(","):
        try:
            first, dash, last = part.partition("-")
            start = int(first)
            end = int(last) if dash else start
        except ValueError:
            raise LayerSpecError(f"layers {spec!r}: {part!r} is not a layer number or range (e.g. 8-20,24)") from None
        if start > end:
            raise LayerSpecError(f"layers {spec!r}: the range {part} is reversed")
        if end >= MAX_LAYER_INDEX:
            raise LayerSpecError(f"layers {spec!r}: layer {end} is out of range")
        if n_layers is not None and end >= n_layers:
            raise LayerSpecError(f"layers {spec!r}: layer {end} does not exist, the model has {n_layers} layers "
                                 f"(0-{n_layers - 1})")
        selected.update(range(start, end + 1))
    return sorted(selected)
