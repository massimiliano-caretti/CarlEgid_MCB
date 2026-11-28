"""
Columnar and scientific array files for carlegid_data (the agent's Python environment: pyarrow, scipy, h5py).

  Parquet          .parquet .pq       pyarrow.parquet: schema, row groups, compression, the per-column statistics
                                      stored in the footer (all rows, without reading them), first rows, statistics
  Feather / Arrow  .feather .arrow    pyarrow IPC: an Arrow IPC file (Feather v2), Feather v1, an IPC stream
                   .arrows .ipc       (.arrows; no footer: its batches are walked to count the rows)
  NetCDF 3         .nc .cdf ...       scipy.io.netcdf_file (classic CDF-1 and 64-bit offset CDF-2; CDF-5 is refused
                                      with a message): dimensions (unlimited marked), global and variable attributes
  NetCDF 4         .nc .nc4 ...       an HDF5 file read with h5py: dimensions from the dimension scales, the
                                      DIMENSION_LIST of every variable, groups, attributes (internal ones hidden)
  HDF5             .h5 .hdf5 .he5     h5py: tree of groups and datasets (shape, type, chunks, compression,
                   .hdf .loom         attributes); external and soft links are listed, never followed, and virtual
                                      / externally stored datasets are not sampled (their data lives in other files)

The format is recognised from the first bytes (PAR1, ARROW1, FEA1, CDF\\x01/\\x02/\\x05, the HDF5 signature), not
only from the extension. Every description is bounded: entries listed, values sampled (the first values of a
leading slice, never the whole array), attribute and text lengths. Statistics skip _FillValue / missing_value and
NaN, and are those of the unpacked values when scale_factor / add_offset are set.

load() returns a pandas DataFrame for the Arrow formats and an ArrayData (dict name -> numpy array, with .dims,
.attrs, .variable_attrs, .variable_dims) for NetCDF and HDF5; save() writes them back (save_arrays below).
"""

from __future__ import annotations

import math
import os

ARROW_SUFFIXES = (".parquet", ".pq", ".feather", ".arrow", ".arrows", ".ipc")
NETCDF_SUFFIXES = (".nc", ".nc3", ".nc4", ".cdf", ".netcdf")
HDF5_SUFFIXES = (".h5", ".hdf5", ".he5", ".hdf", ".loom")
ARRAY_SUFFIXES = ARROW_SUFFIXES + NETCDF_SUFFIXES + HDF5_SUFFIXES

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"
HDF4_SIGNATURE = b"\x0e\x03\x13\x01"
MAX_ENTRIES = 200                 # groups / datasets / variables listed
MAX_ATTRIBUTES = 20               # attributes shown per object
SAMPLE_VALUES = 6                 # values in a sample
STATS_VALUES = 1_000_000          # values read for the statistics of one array (a leading slice)
ATTRIBUTE_CHARS = 120
NETCDF_INTERNAL = {"CLASS", "NAME", "REFERENCE_LIST", "DIMENSION_LIST", "_Netcdf4Dimid", "_Netcdf4Coordinates",
                   "_nc3_strict", "_NCProperties", "_SuperblockVersion", "_IsNetcdf4"}
DIMENSION_ONLY = "This is a netCDF dimension but not a netCDF variable"

ARROW_NOTE = ("Load it in run_python / python_session with: import carlegid_data; df = carlegid_data.load(path)  "
              "(pandas DataFrame; columns=[...] / max_rows=N to read less); write with carlegid_data.save(df, "
              "'outputs/name.parquet' | '.feather' | '.arrow' | '.csv')")
ARRAYS_NOTE = ("Load it in run_python / python_session with: import carlegid_data; data = carlegid_data.load(path)  "
               "(dict name -> numpy array, data.dims, data.attrs, data.variable_attrs; variables=[...] to read only "
               "some); write with carlegid_data.save(data, 'outputs/name.nc' | '.nc4' | '.h5')")


def suffix_of(path: str) -> str:
    return os.path.splitext(os.path.basename(path).lower())[1]


def short(value, limit: int = ATTRIBUTE_CHARS) -> str:
    text = str(value).replace("\n", " ").replace("\r", " ")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def number_text(value) -> str:
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else f"{value:.6g}"
    return str(value)


def sniff(path: str) -> str:
    """'parquet' | 'arrow_file' | 'feather_v1' | 'netcdf3' | 'cdf5' | 'hdf5' | 'hdf4' | '' (unknown)."""
    with open(path, "rb") as handle:
        head = handle.read(520)
    if head[:4] == b"PAR1":
        return "parquet"
    if head[:6] == b"ARROW1":
        return "arrow_file"
    if head[:4] == b"FEA1":
        return "feather_v1"
    if head[:3] == b"CDF" and head[3:4] in (b"\x01", b"\x02"):
        return "netcdf3"
    if head[:3] == b"CDF" and head[3:4] == b"\x05":
        return "cdf5"
    # HDF5: the superblock is at 0, 512, 1024, ... (a user block may precede it)
    if head[:8] == HDF5_SIGNATURE or head[512:520] == HDF5_SIGNATURE:
        return "hdf5"
    if head[:4] == HDF4_SIGNATURE:
        return "hdf4"
    return ""


def is_array_file(path: str) -> bool:
    return suffix_of(path) in ARRAY_SUFFIXES


# ---------------------------------------------------------------------------
# Shared: attributes, bounded samples, statistics
# ---------------------------------------------------------------------------

def attribute_text(value) -> str:
    import numpy as np
    if isinstance(value, bytes):
        return short(value.decode("utf-8", "replace"))
    if isinstance(value, np.ndarray):
        if value.dtype.kind == "S":
            value = [v.decode("utf-8", "replace") for v in value.ravel()[:SAMPLE_VALUES * 2]]
            return short(value[0] if len(value) == 1 else value)
        if value.size == 1:
            return number_text(value.ravel()[0].item())
        items = [number_text(v.item()) if hasattr(v, "item") else str(v) for v in value.ravel()[:SAMPLE_VALUES * 2]]
        return short("[" + ", ".join(items) + (", …" if value.size > len(items) else "") + "]")
    if hasattr(value, "item") and not isinstance(value, str):
        try:
            return number_text(value.item())
        except (TypeError, ValueError):
            pass
    return short(value)


def attribute_lines(attributes: dict, indent: str, hidden=frozenset()) -> list[str]:
    shown = [(k, v) for k, v in attributes.items() if k not in hidden]
    lines = [f"{indent}@{name} = {attribute_text(value)}" for name, value in shown[:MAX_ATTRIBUTES]]
    if len(shown) > MAX_ATTRIBUTES:
        lines.append(f"{indent}... and {len(shown) - MAX_ATTRIBUTES} more attributes")
    return lines


def bounded_read(array, shape: tuple, limit: int = STATS_VALUES):
    """
    At most ~limit values of an array-like (h5py dataset, scipy netcdf variable, numpy array) without reading it all:
    the first k entries of the first axis whose inner block fits, the axes before it fixed at 0.
    """
    import numpy as np
    if not shape:
        return np.asarray(array[()])
    index: list = []
    for axis in range(len(shape)):
        inner = math.prod(shape[axis + 1:])
        if inner <= limit or axis == len(shape) - 1:
            index.append(slice(0, max(1, limit // max(1, inner))))
            break
        index.append(0)
    return np.asarray(array[tuple(index)])


def char_strings(data):
    """A NetCDF char array (dtype S1, last axis = characters) as strings."""
    import numpy as np
    if data.ndim == 0:
        return [data.item().decode("utf-8", "replace") if isinstance(data.item(), bytes) else str(data.item())]
    rows = np.asarray(data).reshape(-1, data.shape[-1])
    return [b"".join(row.tolist()).decode("utf-8", "replace").rstrip("\x00") for row in rows]


def text_attribute(value) -> str:
    return value.decode("latin-1", "replace") if isinstance(value, bytes) else str(value or "")


def unpacked(data, attributes: dict):
    """Values with _FillValue / missing_value / NaN removed and scale_factor / add_offset applied (1-D float)."""
    import numpy as np
    flat = np.asarray(data).ravel()
    if flat.dtype.kind not in "biuf":
        return None
    values = flat.astype("float64")
    mask = ~np.isfinite(values)
    for key in ("_FillValue", "missing_value"):
        if key in attributes:
            for missing in np.atleast_1d(np.asarray(attributes[key])).ravel():
                try:
                    mask |= values == float(missing)
                except (TypeError, ValueError):
                    pass
    values = values[~mask]
    scale = attributes.get("scale_factor")
    offset = attributes.get("add_offset")
    if scale is not None:
        values = values * float(np.asarray(scale).ravel()[0])
    if offset is not None:
        values = values + float(np.asarray(offset).ravel()[0])
    return values, int(mask.sum())


def array_summary(data, attributes: dict, total: int) -> str:
    """'sample=[...] n=.. mean=.. sd=.. min=.. max=.. missing=..' over the values read (bounded)."""
    if data.dtype.kind == "S" and data.dtype.itemsize == 1 and data.ndim >= 1:
        strings = char_strings(data)
        return "text sample=" + short([s for s in strings[:SAMPLE_VALUES]], 160)
    if data.dtype.kind in "SUO":
        sample = [v.decode("utf-8", "replace") if isinstance(v, bytes) else v for v in data.ravel()[:SAMPLE_VALUES]]
        return "sample=" + short(sample, 160)
    if data.dtype.kind == "b":
        flat = data.ravel()
        return f"true={int(flat.sum())} false={int(flat.size - flat.sum())}"
    result = unpacked(data, attributes)
    if result is None:
        return f"type {data.dtype} (not summarised)"
    values, missing = result
    sample = ", ".join(number_text(float(v)) for v in values[:SAMPLE_VALUES])
    text = f"sample=[{sample}]"
    if values.size:
        text += (f" n={values.size} mean={values.mean():.4g} sd={values.std(ddof=1) if values.size > 1 else 0.0:.4g}"
                 f" min={number_text(float(values.min()))} max={number_text(float(values.max()))}")
    text += f" missing={missing}"
    if data.size < total:
        text += f" (over the first {data.size} of {total} values)"
    return text


# ---------------------------------------------------------------------------
# Parquet / Feather / Arrow IPC
# ---------------------------------------------------------------------------

def arrow_kind(path: str) -> str:
    kind = sniff(path)
    if kind in ("parquet", "arrow_file", "feather_v1"):
        return kind
    if suffix_of(path) in (".arrows", ".ipc", ".arrow", ".feather"):
        return "arrow_stream"                          # an IPC stream has no magic: it starts with a message
    raise ValueError("not a Parquet / Feather / Arrow IPC file (no PAR1 / ARROW1 / FEA1 signature)")


def arrow_variable(field) -> dict:
    import pyarrow as pa
    kind_of = field.type
    if pa.types.is_dictionary(kind_of):
        kind_of = kind_of.value_type
    if pa.types.is_integer(kind_of) or pa.types.is_floating(kind_of) or pa.types.is_decimal(kind_of):
        kind = "numeric"
    elif pa.types.is_temporal(kind_of):
        kind = "date"
    elif pa.types.is_boolean(kind_of):
        kind = "boolean"
    else:
        kind = "string"
    label = ""
    if field.metadata:
        label = "; ".join(f"{k.decode('utf-8', 'replace')}={v.decode('utf-8', 'replace')}"
                          for k, v in list(field.metadata.items())[:4])
    return {"name": field.name, "label": label, "type": kind, "width": 0,
            "format": str(field.type) + ("" if field.nullable else " not null"), "value_labels": {}, "missing": [],
            "missing_range": None, "measure": "nominal" if kind in ("boolean",) or pa.types.is_dictionary(field.type)
            else None}


def schema_notes(schema) -> list[str]:
    notes = []
    for key, value in (schema.metadata or {}).items():
        name = key.decode("utf-8", "replace")
        if name in ("pandas", "ARROW:schema"):
            continue
        notes.append(f"metadata {name} = {short(value.decode('utf-8', 'replace'), 200)}")
        if len(notes) >= 5:
            break
    return notes


def parquet_footer_statistics(metadata, names: list[str]) -> list[str]:
    """min / max / nulls of every column from the footer's row-group statistics (all rows, no data read)."""
    columns: dict[str, dict] = {}
    for group in range(min(metadata.num_row_groups, 2000)):
        row_group = metadata.row_group(group)
        for index in range(row_group.num_columns):
            chunk = row_group.column(index)
            entry = columns.setdefault(chunk.path_in_schema, {"min": None, "max": None, "nulls": 0, "known": True,
                                                              "compression": chunk.compression})
            statistics = chunk.statistics
            if statistics is None:
                entry["known"] = False
                continue
            if statistics.null_count is not None:
                entry["nulls"] += statistics.null_count
            if statistics.has_min_max:
                try:
                    entry["min"] = statistics.min if entry["min"] is None else min(entry["min"], statistics.min)
                    entry["max"] = statistics.max if entry["max"] is None else max(entry["max"], statistics.max)
                except TypeError:
                    entry["known"] = False
    lines = []
    for name, entry in list(columns.items())[:60]:
        span = (f"min={short(entry['min'], 40)} max={short(entry['max'], 40)} "
                if entry["min"] is not None else "")
        lines.append(f"  {name}: {span}nulls={entry['nulls']} compression={entry['compression']}"
                     + ("" if entry["known"] else " (statistics missing in some row groups)"))
    return lines


def arrow_batches(path: str, kind: str, max_rows: int | None, columns: list[str] | None = None):
    """(schema, list of record batches holding at most max_rows rows, total rows or None, notes)."""
    import pyarrow as pa
    import pyarrow.ipc as ipc
    batches, read = [], 0

    def keep(batch):
        nonlocal read
        if max_rows is not None and read >= max_rows:
            return False
        if max_rows is not None and read + batch.num_rows > max_rows:
            batch = batch.slice(0, max_rows - read)
        if columns:
            batch = batch.select(columns)
        batches.append(batch)
        read += batch.num_rows
        return True

    notes: list[str] = []
    if kind == "parquet":
        import pyarrow.parquet as pq
        parquet = pq.ParquetFile(path)
        metadata = parquet.metadata
        notes.append(f"{metadata.num_row_groups} row groups, format version {metadata.format_version}"
                     + (f", written by {short(metadata.created_by, 80)}" if metadata.created_by else ""))
        if max_rows != 0:
            for batch in parquet.iter_batches(batch_size=min(65536, max_rows or 65536), columns=columns):
                if not keep(batch):
                    break
        schema = parquet.schema_arrow
        total = metadata.num_rows
    elif kind == "feather_v1":
        import pyarrow.feather as feather
        table = feather.read_table(path, columns=columns)
        schema, total = table.schema, table.num_rows
        notes.append("Feather version 1 (legacy): read whole")
        for batch in table.to_batches():
            if not keep(batch):
                break
    elif kind == "arrow_file":
        with pa.OSFile(path, "rb") as source:          # read into memory (no map left open on the file)
            reader = ipc.open_file(source)
            schema, total = reader.schema, 0
            notes.append(f"Arrow IPC file (Feather v2), {reader.num_record_batches} record batches")
            for index in range(reader.num_record_batches):
                batch = reader.get_batch(index)
                total += batch.num_rows
                if max_rows is None or read < max_rows:
                    keep(batch)
    else:
        with pa.OSFile(path, "rb") as source:
            reader = ipc.open_stream(source)
            schema, total, count = reader.schema, 0, 0
            for batch in reader:
                total += batch.num_rows
                count += 1
                if max_rows is None or read < max_rows:
                    keep(batch)
            notes.append(f"Arrow IPC stream, {count} record batches")
    if columns:
        schema = pa.schema([schema.field(name) for name in columns])
    return schema, batches, total, notes


def arrow_field_count(path: str, kind: str) -> int:
    """Columns of the schema (read from the footer / first message only), to bound the rows read."""
    import pyarrow as pa
    if kind == "parquet":
        import pyarrow.parquet as pq
        return len(pq.ParquetFile(path).schema_arrow)
    if kind == "feather_v1":
        return 50
    with pa.OSFile(path, "rb") as source:
        reader = pa.ipc.open_file(source) if kind == "arrow_file" else pa.ipc.open_stream(source)
        return len(reader.schema)


def describe_arrow(path: str, stats_rows, table_class, describe_table) -> str:
    """Description of a Parquet / Feather / Arrow file through carlegid_data's table description."""
    import pyarrow as pa
    kind = arrow_kind(path)
    rows = stats_rows(arrow_field_count(path, kind))
    schema, batches, total, notes = arrow_batches(path, kind, rows)
    table = pa.Table.from_batches(batches, schema=schema) if batches else schema.empty_table()
    columns = {}
    for name, column in zip(table.column_names, table.columns):
        columns[name] = column.to_pylist()
    variables = [arrow_variable(field) for field in schema]
    names = {"parquet": "Parquet", "arrow_file": "Arrow IPC file / Feather v2", "feather_v1": "Feather v1",
             "arrow_stream": "Arrow IPC stream"}
    meta = {"format": names[kind], "backend": f"pyarrow {pa.__version__}", "rows": total, "file_label": "",
            "weight": None, "encoding": None, "notes": notes + schema_notes(schema), "variables": variables,
            "program_note": ARROW_NOTE}
    text = describe_table(table_class(meta, columns))
    if kind == "parquet":
        import pyarrow.parquet as pq
        footer = parquet_footer_statistics(pq.ParquetFile(path).metadata, table.column_names)
        if footer:
            text += "\n\nColumn statistics stored in the file (all rows, from the footer):\n" + "\n".join(footer)
    return text


def load_arrow(path: str, max_rows: int | None = None, columns: list[str] | None = None):
    """A pandas DataFrame; df.attrs['carlegid'] = format, schema (types as text), file metadata notes."""
    import pyarrow as pa
    kind = arrow_kind(path)
    schema, batches, total, notes = arrow_batches(path, kind, max_rows, columns)
    table = pa.Table.from_batches(batches, schema=schema) if batches else schema.empty_table()
    frame = table.to_pandas()
    frame.attrs["carlegid"] = {"format": kind, "rows": total, "notes": notes + schema_notes(schema),
                               "schema": {field.name: str(field.type) for field in schema}}
    return frame


def save_arrow(frame, path: str, compression: str | None = None) -> str:
    """DataFrame / pyarrow Table / dict of columns -> .parquet/.pq, .feather/.arrow (IPC file), .arrows (stream)."""
    import pyarrow as pa
    if isinstance(frame, dict):
        table = pa.table(frame)
    elif isinstance(frame, pa.Table):
        table = frame
    else:
        import pandas as pd
        frame = frame.copy()
        frame.attrs = {}                               # the metadata dict is not part of the stored schema
        table = pa.Table.from_pandas(frame, preserve_index=not isinstance(frame.index, pd.RangeIndex))
    suffix = suffix_of(path)
    if suffix in (".parquet", ".pq"):
        import pyarrow.parquet as pq
        pq.write_table(table, path, compression=compression or "snappy")
    elif suffix in (".feather", ".arrow", ".ipc"):
        import pyarrow.feather as feather
        feather.write_feather(table, path, compression=compression or "uncompressed")
    elif suffix == ".arrows":
        with pa.OSFile(path, "wb") as sink, pa.ipc.new_stream(sink, table.schema) as writer:
            writer.write_table(table)
    else:
        raise ValueError(f"not an Arrow format: {suffix}")
    return path


# ---------------------------------------------------------------------------
# NetCDF / HDF5 data returned by load()
# ---------------------------------------------------------------------------

class ArrayData(dict):
    """
    name -> numpy array (HDF5: the dataset path without the leading '/', 'group/name').
    dims: {dimension: size} (NetCDF; HDF5 dimension scales), unlimited: names of unlimited dimensions,
    attrs: global attributes, variable_attrs: {name: {attribute: value}}, variable_dims: {name: (dimension, ...)}.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dims: dict = {}
        self.unlimited: list = []
        self.attrs: dict = {}
        self.variable_attrs: dict = {}
        self.variable_dims: dict = {}
        self.format: str = ""


def decode_variable(data, attributes: dict):
    """CF decoding: _FillValue / missing_value -> NaN, scale_factor / add_offset applied (numeric arrays only)."""
    import numpy as np
    keys = ("_FillValue", "missing_value", "scale_factor", "add_offset")
    if data.dtype.kind not in "iuf" or not any(k in attributes for k in keys):
        return data
    values = data.astype("float64")
    for key in ("_FillValue", "missing_value"):
        if key in attributes:
            for missing in np.atleast_1d(np.asarray(attributes[key])).ravel():
                values[values == float(missing)] = np.nan
    if "scale_factor" in attributes:
        values = values * float(np.asarray(attributes["scale_factor"]).ravel()[0])
    if "add_offset" in attributes:
        values = values + float(np.asarray(attributes["add_offset"]).ravel()[0])
    return values


def plain_attributes(attributes) -> dict:
    result = {}
    for key, value in dict(attributes).items():
        key = key.decode("utf-8", "replace") if isinstance(key, bytes) else str(key)
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        result[key] = value
    return result


# -- NetCDF 3 (scipy) ---------------------------------------------------------------------------------------------

def open_netcdf3(path: str, mmap: bool):
    import scipy.io
    return scipy.io.netcdf_file(path, "r", mmap=mmap, maskandscale=False)


def describe_netcdf3(path: str) -> str:
    with open(path, "rb") as handle:
        version = handle.read(4)[3]
    handle = open_netcdf3(path, mmap=True)               # values read on demand: only the bounded samples
    variables = []
    try:
        lines = [f"NetCDF 3 ({'classic CDF-1' if version == 1 else '64-bit offset CDF-2'}, read with scipy.io)"]
        record_dimension = None
        dims = []
        for name, size in handle.dimensions.items():
            if size is None:
                record_dimension = name
                size = getattr(handle, "_recs", None)
                dims.append(f"{name}={size if size is not None else '?'} (unlimited)")
            else:
                dims.append(f"{name}={size}")
        lines.append("Dimensions: " + (", ".join(dims) if dims else "none"))
        global_attributes = plain_attributes(handle._attributes)
        if global_attributes:
            lines.append("Global attributes:")
            lines.extend(attribute_lines(global_attributes, "  "))
        variables = list(handle.variables.items())
        lines.append(f"\nVariables ({len(variables)}):")
        for name, variable in variables[:MAX_ENTRIES]:
            attributes = plain_attributes(variable._attributes)
            shape = tuple(variable.shape)
            unlimited = " (record variable)" if record_dimension and record_dimension in variable.dimensions else ""
            lines.append(f"  {name}({', '.join(variable.dimensions)}) {variable.typecode()} {variable.data.dtype} "
                         f"shape={shape}{unlimited}")
            lines.extend(attribute_lines(attributes, "      "))
            try:
                data = bounded_read(variable.data, shape).copy()     # a copy: nothing keeps the map alive
                lines.append("      " + array_summary(data, attributes, math.prod(shape) if shape else 1))
            except (ValueError, TypeError, IndexError, MemoryError) as exc:
                lines.append(f"      (values not read: {exc})")
        if len(variables) > MAX_ENTRIES:
            lines.append(f"  ... and {len(variables) - MAX_ENTRIES} more variables")
        return "\n".join(lines) + "\n\n" + ARRAYS_NOTE
    finally:
        variables = variable = None                        # noqa: F841 (no reference left to the closing map)
        handle.close()


def load_netcdf3(path: str, decode: bool, names: list[str] | None) -> ArrayData:
    import numpy as np
    handle = open_netcdf3(path, mmap=False)
    try:
        result = ArrayData()
        result.format = "netcdf3"
        for name, size in handle.dimensions.items():
            if size is None:
                result.unlimited.append(name)
                size = getattr(handle, "_recs", 0)
            result.dims[name] = size
        result.attrs = plain_attributes(handle._attributes)
        for name, variable in handle.variables.items():
            if names and name not in names:
                continue
            attributes = plain_attributes(variable._attributes)
            data = np.array(variable.data, copy=True)
            if data.dtype.kind == "S" and data.dtype.itemsize == 1 and data.ndim >= 1:
                data = np.array(char_strings(data), dtype=object).reshape(data.shape[:-1]) if data.ndim > 1 \
                    else np.array(char_strings(data)[0])
            result[name] = decode_variable(data, attributes) if decode else data
            result.variable_attrs[name] = attributes
            result.variable_dims[name] = tuple(variable.dimensions)
        return result
    finally:
        handle.close()


# -- HDF5 / NetCDF 4 (h5py) ------------------------------------------------------------------------------------

def h5_attributes(obj) -> dict:
    result = {}
    for key in list(obj.attrs.keys())[:MAX_ATTRIBUTES * 4]:
        try:
            result[key] = obj.attrs[key]
        except (OSError, TypeError, ValueError, KeyError) as exc:   # an attribute of an unsupported type
            result[key] = f"(not readable: {type(exc).__name__})"
    return plain_attributes(result)


def is_dimension_scale(obj) -> bool:
    value = obj.attrs.get("CLASS")
    return (value.decode("latin-1") if isinstance(value, bytes) else str(value or "")) == "DIMENSION_SCALE"


def dimension_names(handle, dataset) -> tuple:
    """Names of the dimensions of a netCDF-4 variable (its DIMENSION_LIST references), or () when it has none."""
    if "DIMENSION_LIST" not in dataset.attrs:
        return (dataset.name.rsplit("/", 1)[-1],) if is_dimension_scale(dataset) else ()
    names = []
    try:
        for references in dataset.attrs["DIMENSION_LIST"]:
            reference = references[0] if len(references) else None
            names.append(handle[reference].name.rsplit("/", 1)[-1] if reference is not None else "?")
    except (KeyError, TypeError, ValueError, OSError):
        return ()
    return tuple(names)


def walk_hdf5(group, prefix: str = ""):
    """(path, kind, object or link) for every entry, depth first, links listed and never followed."""
    import h5py
    for name in group.keys():
        path = f"{prefix}/{name}"
        link = group.get(name, getlink=True)
        if isinstance(link, h5py.ExternalLink):
            yield path, "external", link
            continue
        if isinstance(link, h5py.SoftLink):
            yield path, "soft", link
            continue
        try:
            obj = group[name]
        except (KeyError, OSError) as exc:
            yield path, "broken", exc
            continue
        if isinstance(obj, h5py.Group):
            yield path, "group", obj
            yield from walk_hdf5(obj, path)
        elif isinstance(obj, h5py.Dataset):
            yield path, "dataset", obj
        else:
            yield path, "other", obj


def dataset_text(handle, dataset, netcdf: bool) -> list[str]:
    attributes = h5_attributes(dataset)
    shape = tuple(dataset.shape) if dataset.shape is not None else ()
    details = [f"{dataset.dtype}", f"shape={shape}"]
    if netcdf:
        dims = dimension_names(handle, dataset)
        if dims:
            details.insert(0, "(" + ", ".join(dims) + ")")
    if dataset.chunks:
        details.append(f"chunks={dataset.chunks}")
    if dataset.compression:
        details.append(f"compression={dataset.compression}"
                       + (f"({dataset.compression_opts})" if dataset.compression_opts is not None else ""))
    if dataset.maxshape and any(size is None for size in dataset.maxshape):
        details.append("unlimited")
    lines = ["      " + " ".join(details)]
    lines.extend(attribute_lines(attributes, "      ", NETCDF_INTERNAL if netcdf else frozenset()))
    if dataset.is_virtual or dataset.external:
        lines.append("      (data stored in other files: not read)")
    elif dataset.shape is None:
        lines.append("      (empty dataset)")
    elif dataset.dtype.kind in "biufSUO" or dataset.dtype.kind == "b":
        try:
            data = bounded_read(dataset, shape)
            lines.append("      " + array_summary(data, attributes, math.prod(shape) if shape else 1))
        except (OSError, TypeError, ValueError, IndexError, MemoryError) as exc:
            lines.append(f"      (values not read: {short(exc, 80)})")
    else:
        lines.append(f"      (compound / special type: {short(dataset.dtype, 100)})")
    return lines


def describe_hdf5(path: str, netcdf: bool = False) -> str:
    import h5py
    with h5py.File(path, "r") as handle:
        root = h5_attributes(handle)
        if not netcdf and ("_NCProperties" in root or any(is_dimension_scale(o) for p, k, o in
                                                           list(walk_hdf5(handle))[:MAX_ENTRIES] if k == "dataset")):
            netcdf = True
        if netcdf:
            lines = ["NetCDF 4 (HDF5 layout, read with h5py " + h5py.version.version + ")"]
            if "_NCProperties" in root:
                lines.append("Written by: " + short(root["_NCProperties"], 160))
        else:
            lines = [f"HDF5 (read with h5py {h5py.version.version})"]
        entries = list(walk_hdf5(handle))
        if netcdf:
            dims = []
            for entry_path, kind, obj in entries:
                if kind == "dataset" and is_dimension_scale(obj):
                    size = obj.shape[0] if obj.shape else 0
                    unlimited = " (unlimited)" if obj.maxshape and obj.maxshape[0] is None else ""
                    dims.append(f"{entry_path.lstrip('/')}={size}{unlimited}")
            lines.append("Dimensions: " + (", ".join(dims[:MAX_ENTRIES]) if dims else "none"))
        hidden = NETCDF_INTERNAL if netcdf else frozenset()
        if any(k not in hidden for k in root):
            lines.append("Global attributes:" if netcdf else "Root attributes:")
            lines.extend(attribute_lines(root, "  ", hidden))
        groups = sum(1 for _, kind, _ in entries if kind == "group")
        datasets = sum(1 for _, kind, _ in entries if kind == "dataset")
        lines.append(f"\n{datasets} datasets in {groups + 1} groups" + (":" if entries else ""))
        for entry_path, kind, obj in entries[:MAX_ENTRIES]:
            if kind == "group":
                lines.append(f"  [group]    {entry_path}")
                lines.extend(attribute_lines(h5_attributes(obj), "      ", hidden))
            elif kind == "dataset":
                pure_dimension = netcdf and text_attribute(obj.attrs.get("NAME", b"")).startswith(DIMENSION_ONLY)
                if pure_dimension:
                    continue                           # a dimension without values: listed under Dimensions
                label = "[variable]" if netcdf else "[dataset] "
                lines.append(f"  {label} {entry_path}")
                lines.extend(dataset_text(handle, obj, netcdf))
            elif kind == "external":
                lines.append(f"  [external link] {entry_path} -> {obj.filename}:{obj.path} (not followed)")
            elif kind == "soft":
                lines.append(f"  [soft link] {entry_path} -> {obj.path} (not followed)")
            else:
                lines.append(f"  [{kind}] {entry_path}")
        if len(entries) > MAX_ENTRIES:
            lines.append(f"  ... and {len(entries) - MAX_ENTRIES} more entries")
    return "\n".join(lines) + "\n\n" + ARRAYS_NOTE


def load_hdf5(path: str, decode: bool, names: list[str] | None, netcdf: bool = False) -> ArrayData:
    import h5py
    import numpy as np
    result = ArrayData()
    with h5py.File(path, "r") as handle:
        result.attrs = {k: v for k, v in h5_attributes(handle).items() if not (netcdf and k in NETCDF_INTERNAL)}
        result.format = "netcdf4" if netcdf or "_NCProperties" in handle.attrs else "hdf5"
        for entry_path, kind, obj in walk_hdf5(handle):
            if kind != "dataset" or obj.is_virtual or obj.external or obj.shape is None:
                continue
            name = entry_path.lstrip("/")
            if is_dimension_scale(obj):
                result.dims[name] = obj.shape[0] if obj.shape else 0
                if obj.maxshape and obj.maxshape[0] is None:
                    result.unlimited.append(name)
                if text_attribute(obj.attrs.get("NAME", b"")).startswith(DIMENSION_ONLY):
                    continue
            if names and name not in names:
                continue
            attributes = {k: v for k, v in h5_attributes(obj).items() if k not in NETCDF_INTERNAL}
            data = obj[()]
            if isinstance(data, bytes):
                data = data.decode("utf-8", "replace")
            elif isinstance(data, np.ndarray) and data.dtype.kind in "SO":
                data = np.vectorize(lambda v: v.decode("utf-8", "replace") if isinstance(v, bytes) else v,
                                    otypes=[object])(data) if data.size else data
            if isinstance(data, np.ndarray) and decode:
                data = decode_variable(data, attributes)
            result[name] = data
            result.variable_attrs[name] = attributes
            dims = dimension_names(handle, obj)
            if dims:
                result.variable_dims[name] = dims
    return result


# ---------------------------------------------------------------------------
# Entry points used by carlegid_data
# ---------------------------------------------------------------------------

def describe_arrays(path: str) -> str:
    """NetCDF / HDF5 description (the format from the first bytes)."""
    kind = sniff(path)
    if kind == "netcdf3":
        return describe_netcdf3(path)
    if kind == "cdf5":
        raise ValueError("NetCDF CDF-5 (64-bit data) is not readable with scipy; convert it with "
                         "`nccopy -k nc4 file.nc out.nc` (netCDF tools) and inspect the result")
    if kind == "hdf5":
        return describe_hdf5(path, netcdf=suffix_of(path) in NETCDF_SUFFIXES)
    if kind == "hdf4":
        raise ValueError("HDF4 file: only HDF5 is readable (convert it with h4toh5 from the HDF Group tools)")
    raise ValueError("not a NetCDF or HDF5 file (no CDF / HDF5 signature)")


def load_arrays(path: str, decode: bool = True, names: list[str] | None = None) -> ArrayData:
    kind = sniff(path)
    if kind == "netcdf3":
        return load_netcdf3(path, decode, names)
    if kind == "hdf5":
        return load_hdf5(path, decode, names, netcdf=suffix_of(path) in NETCDF_SUFFIXES)
    describe_arrays(path)                                    # raises the readable error
    raise ValueError("unsupported file")


def as_arrays(data) -> ArrayData:
    """An ArrayData from a dict of arrays, a DataFrame (one variable per column) or an ArrayData."""
    import numpy as np
    if isinstance(data, ArrayData):
        return data
    result = ArrayData()
    if hasattr(data, "columns") and hasattr(data, "index"):        # a pandas DataFrame
        for column in data.columns:
            result[str(column)] = data[column].to_numpy()
            result.variable_dims[str(column)] = ("index",)
        result.dims["index"] = len(data)
        result.attrs = {k: v for k, v in dict(getattr(data, "attrs", {})).items() if isinstance(v, (str, int, float))}
        return result
    if isinstance(data, np.ndarray):
        data = {"data": data}
    if not isinstance(data, dict):
        raise TypeError("save() takes a dict of arrays, a DataFrame or the data load() returned")
    for name, value in data.items():
        result[str(name)] = value if isinstance(value, dict) else np.asarray(value)
    return result


def netcdf_dims_for(data: ArrayData, name: str, array) -> tuple:
    dims = tuple(data.variable_dims.get(name) or ())
    if len(dims) == array.ndim:
        return dims
    return tuple(f"{name}_dim{i}" for i in range(array.ndim))


def save_netcdf3(data, path: str) -> str:
    """NetCDF 3 64-bit offset (CDF-2) with scipy: numeric and text variables, dimensions, attributes."""
    import numpy as np
    import scipy.io
    data = as_arrays(data)
    sizes: dict[str, int | None] = {}
    prepared = {}
    for name, value in data.items():
        if isinstance(value, dict):
            raise TypeError(f"{name}: groups need NetCDF 4 / HDF5 (save to .nc4 or .h5)")
        array = np.asarray(value)
        if array.dtype.kind in "UO":
            text = [str(v) for v in array.ravel()]
            width = max([1, *[len(t.encode("utf-8")) for t in text]])
            chars = np.array([list(t.encode("utf-8").ljust(width, b"\x00")) for t in text], dtype="uint8")
            array = chars.view("S1").reshape(array.shape + (width,))
            dims = netcdf_dims_for(data, name, np.empty(array.shape[:-1])) + (f"{name}_strlen",)
        elif array.dtype.kind == "b":
            array = array.astype("int8")
            dims = netcdf_dims_for(data, name, array)
        elif array.dtype.kind in "iuf":
            if array.dtype.kind == "u" or array.dtype.itemsize == 8 and array.dtype.kind == "i":
                array = array.astype("int32") if array.size == 0 or np.abs(array).max() < 2 ** 31 else \
                    array.astype("float64")                  # NetCDF 3 has no unsigned or 64-bit integers
            dims = netcdf_dims_for(data, name, array)
        else:
            raise TypeError(f"{name}: type {array.dtype} cannot be stored in NetCDF 3")
        for dim, size in zip(dims, array.shape):
            if sizes.get(dim, size) != size:
                raise ValueError(f"dimension {dim} has two sizes ({sizes[dim]} and {size})")
            sizes[dim] = size
        prepared[name] = (array, dims)
    with scipy.io.netcdf_file(path, "w", version=2) as handle:
        for key, value in data.attrs.items():
            setattr(handle, key, value)
        for dim, size in sizes.items():
            handle.createDimension(dim, None if dim in data.unlimited else size)
        for name, (array, dims) in prepared.items():
            variable = handle.createVariable(name, array.dtype, dims)
            if array.ndim:
                variable[:] = array
            else:
                variable.assignValue(array)
            for key, value in (data.variable_attrs.get(name) or {}).items():
                setattr(variable, key, value)
    return path


def save_hdf5(data, path: str, netcdf4: bool = False, compression: str | None = "gzip") -> str:
    """
    HDF5 with h5py: nested dicts become groups, arrays datasets (gzip-compressed when larger than 1 KB), attributes.
    netcdf4=True (.nc4 / .nc): the NetCDF 4 layout, dimensions as HDF5 dimension scales attached to the variables.
    """
    import h5py
    import numpy as np
    data = as_arrays(data)
    string_type = h5py.string_dtype("utf-8")

    def write(group, name, value, unlimited: bool = False):
        if isinstance(value, dict):
            child = group.create_group(name)
            for key, item in value.items():
                write(child, str(key), item)
            return
        array = np.asarray(value)
        # an unlimited first dimension (NetCDF 4 record dimension) = a resizable, chunked dataset
        options = {"maxshape": (None,) + array.shape[1:]} if unlimited and array.ndim else {}
        if array.dtype.kind in "UO":
            array = np.array([str(v) for v in array.ravel()], dtype=object).reshape(array.shape)
            group.create_dataset(name, data=array, dtype=string_type, **options)
            return
        if compression and array.nbytes > 1024 and array.ndim:
            options["compression"] = compression
        group.create_dataset(name, data=array, **options)

    with h5py.File(path, "w") as handle:
        for key, value in data.attrs.items():
            handle.attrs[key] = value
        dims = {}
        if netcdf4:
            used = {d for name in data for d in netcdf_dims_for(data, name, np.asarray(data[name]))
                    if not isinstance(data[name], dict)}
            for dim in used:
                if dim in data:
                    continue                                  # a coordinate variable is its own dimension scale
                size = data.dims.get(dim)
                if size is None:
                    size = next(np.asarray(data[n]).shape[i] for n in data if not isinstance(data[n], dict)
                                for i, d in enumerate(netcdf_dims_for(data, n, np.asarray(data[n]))) if d == dim)
                scale = handle.create_dataset(dim, shape=(size,), dtype="f4",
                                              maxshape=(None,) if dim in data.unlimited else None)
                scale.make_scale(f"{DIMENSION_ONLY}.{size:10d}")
                dims[dim] = scale
        for name, value in data.items():
            first = netcdf_dims_for(data, name, np.asarray(value))[:1] if netcdf4 and not isinstance(value, dict) else ()
            write(handle, name, value, unlimited=bool(first) and first[0] in data.unlimited)
            for key, attribute in (data.variable_attrs.get(name) or {}).items():
                handle[name].attrs[key] = attribute
        if netcdf4:
            for name, value in data.items():
                if isinstance(value, dict):
                    continue
                names = netcdf_dims_for(data, name, np.asarray(value))
                if names == (name,):
                    handle[name].make_scale(name)
                    dims[name] = handle[name]
            for name, value in data.items():
                if isinstance(value, dict) or name in dims:
                    continue
                for axis, dim in enumerate(netcdf_dims_for(data, name, np.asarray(value))):
                    if dim in dims:
                        handle[name].dims[axis].attach_scale(dims[dim])
    return path


def save_arrays(data, path: str, compression: str | None = None) -> str:
    suffix = suffix_of(path)
    if suffix in (".nc", ".nc3", ".cdf", ".netcdf"):
        return save_netcdf3(data, path)
    if suffix == ".nc4":
        return save_hdf5(data, path, netcdf4=True, compression=compression or "gzip")
    if suffix in (".h5", ".hdf5", ".he5", ".hdf"):
        return save_hdf5(data, path, compression=compression or "gzip")
    raise ValueError(f"not a NetCDF / HDF5 format: {suffix}")
