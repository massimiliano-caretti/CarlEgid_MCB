"""
Single-cell matrices, metadata only (the expression values are never loaded):

  AnnData .h5ad   (h5py) n_obs x n_vars, X dense or sparse (CSR / CSC, stored values), obs / var columns with their
                  kind (categorical with its categories, numeric, text), layers, obsm / varm / obsp embeddings with
                  their shapes, uns keys, a raw matrix
  Loom            (h5py) /matrix genes x cells, row / column attributes, layers, graphs
  10x .mtx        the Matrix Market header (features x barcodes, stored values, density) and the companion files of
                  the same folder: barcodes.tsv(.gz), features.tsv(.gz) / genes.tsv(.gz) with the feature types

h5py is optional: without it the HDF5 files get an "install h5py" message. HDF5 objects are visited with bounded
counts (MAX_KEYS) and categories are read only when few.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files.textio import Budget, BoundedReader, decode, human_bytes

MAX_KEYS = 200
MAX_CATEGORIES_READ = 5000
SHOWN_COLUMNS = 40
SHOWN_CATEGORIES = 6


def _h5py():
    try:
        import h5py  # type: ignore
    except ImportError as exc:
        raise ScienceError("h5py is not installed in the engine's Python (pip install h5py) to read .h5ad / .loom "
                           "files") from exc
    return h5py


def _attr(node, name: str, default=None):
    try:
        value = node.attrs.get(name, default)
    except (OSError, KeyError, TypeError):
        return default
    return value.decode() if isinstance(value, bytes) else value


def _shape(node) -> tuple[int, ...] | None:
    shape = _attr(node, "shape")
    if shape is not None:
        return tuple(int(x) for x in shape)
    return tuple(int(x) for x in node.shape) if hasattr(node, "shape") else None


def _matrix_text(node) -> str:
    encoding = _attr(node, "encoding-type") or _attr(node, "h5sparse_format")
    shape = _shape(node)
    dims = " x ".join(f"{d:,}" for d in shape) if shape else "?"
    if hasattr(node, "keys") and "data" in node:
        stored = int(node["data"].shape[0])
        cells = 1
        for d in shape or ():
            cells *= d
        density = f", density {100 * stored / cells:.2f}%" if cells else ""
        return f"{dims} sparse {encoding or ''} ({stored:,} stored values{density}, {node['data'].dtype})".replace("  ", " ")
    return f"{dims} dense ({getattr(node, 'dtype', '?')})"


def _keys(group) -> list[str]:
    keys = []
    for number, key in enumerate(group.keys()):
        if number >= MAX_KEYS:
            keys.append("...")
            break
        keys.append(key)
    return keys


def _column(group, name: str) -> str:
    node = group[name]
    if hasattr(node, "keys"):                               # categorical (categories + codes) or nullable
        if "categories" in node:
            categories = node["categories"]
            count = int(categories.shape[0])
            shown = ""
            if count <= MAX_CATEGORIES_READ:
                values = [decode(v) if isinstance(v, bytes) else str(v) for v in categories[:SHOWN_CATEGORIES]]
                shown = ": " + ", ".join(values) + (" ..." if count > SHOWN_CATEGORIES else "")
            return f"{name} (categorical, {count} categories{shown})"
        return f"{name} ({_attr(node, 'encoding-type') or 'group'})"
    if "categories" in node.attrs:                          # older AnnData: codes + a reference to the categories
        return f"{name} (categorical)"
    kind = node.dtype.kind
    return f"{name} ({'numeric' if kind in 'iufb' else 'text' if kind in 'SOU' else str(node.dtype)})"


def _dataframe(group, label: str) -> tuple[int, list[str]]:
    """(rows, column descriptions) of an AnnData dataframe group (or an old compound dataset)."""
    if not hasattr(group, "keys"):                          # AnnData < 0.7: a compound dataset
        names = list(group.dtype.names or ())
        return int(group.shape[0]), [n for n in names if n != "index"]
    index_name = _attr(group, "_index", "_index")
    rows = int(group[index_name].shape[0]) if index_name in group else 0
    order = _attr(group, "column-order")
    names = [decode(n) if isinstance(n, bytes) else str(n) for n in (order if order is not None else [])]
    if not names:
        names = [k for k in _keys(group) if k not in (index_name, "__categories")]
    return rows, [_column(group, n) for n in names[:SHOWN_COLUMNS] if n in group] + (
        [f"... {len(names) - SHOWN_COLUMNS} more"] if len(names) > SHOWN_COLUMNS else [])


def describe_h5ad(path: Path) -> str:
    h5py = _h5py()
    with h5py.File(path, "r") as root:
        n_obs, obs = _dataframe(root["obs"], "obs") if "obs" in root else (0, [])
        n_vars, var = _dataframe(root["var"], "var") if "var" in root else (0, [])
        lines = [f"AnnData file {path.name} ({human_bytes(path.stat().st_size)}): "
                 f"{n_obs:,} observations (cells) x {n_vars:,} variables (genes)"]
        version = _attr(root, "encoding-version")
        if version:
            lines[0] += f", encoding {version}"
        if "X" in root:
            lines.append(f"X: {_matrix_text(root['X'])}")
        lines.append(f"obs columns ({len(obs)}): " + ("; ".join(obs) or "none"))
        lines.append(f"var columns ({len(var)}): " + ("; ".join(var) or "none"))
        for key in ("layers", "obsm", "varm", "obsp", "varp"):
            if key in root and hasattr(root[key], "keys") and len(root[key]):
                group = root[key]
                listed = [f"{k} {_matrix_text(group[k])}" if k != "..." else k for k in _keys(group)]
                lines.append(f"{key}: " + "; ".join(listed))
        if "uns" in root and len(root["uns"]):
            lines.append("uns: " + ", ".join(_keys(root["uns"])))
        if "raw" in root:
            raw = root["raw"]
            raw_x = raw.get("X") if hasattr(raw, "get") else None
            lines.append("raw: " + (_matrix_text(raw_x) if raw_x is not None else "present"))
    return "\n".join(lines)


def describe_loom(path: Path) -> str:
    h5py = _h5py()
    with h5py.File(path, "r") as root:
        if "matrix" not in root:
            raise ScienceError("a .loom file without /matrix")
        genes, cells = (int(x) for x in root["matrix"].shape[:2])
        lines = [f"Loom file {path.name} ({human_bytes(path.stat().st_size)}): {genes:,} genes (rows) x "
                 f"{cells:,} cells (columns), {root['matrix'].dtype}"]
        version = _attr(root, "LOOM_SPEC_VERSION") or (_attr(root["attrs"], "LOOM_SPEC_VERSION")
                                                       if "attrs" in root else None)
        if version:
            lines[0] += f", spec {version}"
        for key, label in (("row_attrs", "Row (gene) attributes"), ("col_attrs", "Column (cell) attributes"),
                           ("layers", "Layers"), ("row_graphs", "Row graphs"), ("col_graphs", "Column graphs")):
            if key in root and len(root[key]):
                lines.append(f"{label}: " + ", ".join(_keys(root[key])))
    return "\n".join(lines)


def _mtx_header(path: Path) -> tuple[str, int, int, int]:
    with BoundedReader(path) as reader:
        banner = ""
        for raw in reader.lines():
            line = decode(raw).strip()
            if line.startswith("%%MatrixMarket"):
                banner = line
                continue
            if not line or line.startswith("%"):
                continue
            parts = line.split()
            if len(parts) >= 3:
                return banner, int(parts[0]), int(parts[1]), int(parts[2])
            if len(parts) == 2:                           # an array (dense) Matrix Market file
                return banner, int(parts[0]), int(parts[1]), int(parts[0]) * int(parts[1])
            break
    raise ScienceError("Matrix Market size line not found")


def _companion(folder: Path, names: tuple[str, ...]) -> Path | None:
    for name in names:
        for candidate in (folder / name, folder / f"{name}.gz"):
            if candidate.is_file():
                return candidate
    return None


def _table_lines(path: Path, limit: int = 2_000_000) -> tuple[int, list[list[str]], Counter]:
    count, first, types = 0, [], Counter()
    with BoundedReader(path) as reader:
        for raw in reader.lines():
            fields = decode(raw).split("\t")
            count += 1
            if len(first) < 5:
                first.append(fields)
            if len(fields) >= 3:
                types[fields[2]] += 1
            if count >= limit:
                break
    return count, first, types


def describe_mtx(path: Path, budget: Budget | None = None) -> str:
    banner, rows, cols, stored = _mtx_header(path)
    density = 100 * stored / (rows * cols) if rows and cols else 0
    lines = [f"Matrix Market file {path.name} ({human_bytes(path.stat().st_size)}): {rows:,} x {cols:,}, "
             f"{stored:,} stored values (density {density:.3f}%)", f"Banner: {banner or 'none'}"]
    folder = path.parent
    features = _companion(folder, ("features.tsv", "genes.tsv"))
    barcodes = _companion(folder, ("barcodes.tsv",))
    if features is not None:
        count, first, types = _table_lines(features)
        names = [f[1] if len(f) > 1 else f[0] for f in first]
        lines.append(f"{features.name}: {count:,} features (rows {'match' if count == rows else 'do NOT match'} the "
                     f"matrix); first: {', '.join(names)}" + (
                         "; types: " + ", ".join(f"{k} {v:,}" for k, v in types.most_common()) if types else ""))
    if barcodes is not None:
        count, first, _ = _table_lines(barcodes)
        lines.append(f"{barcodes.name}: {count:,} barcodes (columns {'match' if count == cols else 'do NOT match'} "
                     f"the matrix); first: {', '.join(f[0] for f in first[:3])}")
    if features is not None and barcodes is not None:
        lines.append("Layout: 10x Genomics (features x barcodes)")
    elif features is None and barcodes is None:
        lines.append("No barcodes.tsv / features.tsv next to the matrix")
    return "\n".join(lines)


def describe(path: Path, budget: Budget) -> str:
    name = path.name.lower()
    if name.endswith(".h5ad"):
        return describe_h5ad(path)
    if name.endswith(".loom"):
        return describe_loom(path)
    return describe_mtx(path, budget)


def short_description(path: Path, budget: Budget) -> str:
    name = path.name.lower()
    if name.endswith((".h5ad", ".loom")):
        h5py = _h5py()
        with h5py.File(path, "r") as root:
            if name.endswith(".loom"):
                genes, cells = (int(x) for x in root["matrix"].shape[:2])
                return f"Loom: {genes:,} genes x {cells:,} cells"
            n_obs = _dataframe(root["obs"], "obs")[0] if "obs" in root else 0
            n_vars = _dataframe(root["var"], "var")[0] if "var" in root else 0
            layers = len(root["layers"]) if "layers" in root else 0
            obsm = ", ".join(list(root["obsm"].keys())[:5]) if "obsm" in root else ""
            return f"AnnData: {n_obs:,} cells x {n_vars:,} genes, {layers} layers" + (f", obsm {obsm}" if obsm else "")
    _banner, rows, cols, stored = _mtx_header(path)
    return f"Matrix Market: {rows:,} x {cols:,}, {stored:,} stored values"
