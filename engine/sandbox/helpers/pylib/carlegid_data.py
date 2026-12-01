"""
Statistical and scientific data files for the agent's Python (run_python, python_session, inspect_file).

    import carlegid_data
    df = carlegid_data.load("survey.sav")          # pandas DataFrame; df.attrs["carlegid"] = labels, formats, missing...
    meta = carlegid_data.metadata(df)               # the same metadata dict
    labelled = carlegid_data.apply_labels(df)       # codes replaced by their value labels (categoricals)
    print(carlegid_data.describe("survey.sav"))     # the text inspect_file shows

Formats and backends (tried in this order; a backend that is not installed is skipped):

  SPSS    .sav .zsav   pyreadstat if installed, else the pure-Python reader carlegid_spss.py (no dependency)
          .por         pyreadstat if installed, else R's foreign::read.spss through Rscript (when R is installed)
  Stata   .dta         pandas.read_stata (variable labels, value labels)
  SAS     .sas7bdat    pandas.read_sas (a header with no known encoding: UTF-8, else Windows-1252, else Latin-1;
                       load(encoding=...) overrides); .xpt (XPORT v5) pandas.read_sas
  MATLAB  .mat         scipy.io.loadmat (v4-v7: structs, cell arrays, MATLAB objects reported as opaque);
                       h5py for v7.3 (HDF5: MATLAB_class of every dataset, char arrays decoded, cells dereferenced)
  R       .rds .rdata .rda  pyreadr (data frames, factors with levels, several objects); objects pyreadr cannot
                       read (lists, models...) through Rscript, only inside CarlEgid's sandbox (CARLEGID_SANDBOX set)
  Arrow   .parquet .pq .feather .arrow .arrows .ipc   pyarrow (schema, row groups, footer statistics, first rows)
  NetCDF  .nc .nc3 .nc4 .cdf .netcdf   NetCDF 3 with scipy.io, NetCDF 4 (HDF5) with h5py: dimensions, attributes
  HDF5    .h5 .hdf5 .he5 .hdf .loom    h5py: groups, datasets, attributes, samples      } carlegid_arrays.py

The files are untrusted data: readers only parse bytes (no pickle, no code from the file), the R fallback runs in
the sandbox with a time limit, and every description is bounded (variables, rows, labels, characters).
load() returns the DataFrame of a single-table format (also Parquet / Feather / Arrow), a dict name -> object for
.mat and .RData files, and an ArrayData (dict name -> numpy array with .dims / .attrs / .variable_attrs) for NetCDF
and HDF5. save(data, path) writes Parquet / Feather / Arrow / CSV from a DataFrame, NetCDF 3 (.nc), NetCDF 4 (.nc4)
and HDF5 (.h5) from a dict of arrays or what load() returned.

Modules: this one (SPSS dispatch, the table description, the public API) re-exports its siblings
carlegid_data_common.py (suffixes, bounds, helpers, Table), carlegid_data_readers.py (SPSS backends, Stata, SAS) and
carlegid_data_matlab_r.py (MATLAB and R files).
"""

from __future__ import annotations

import csv  # noqa: F401
import math
import os
import shutil
import subprocess  # noqa: F401
import sys
import tempfile  # noqa: F401
from collections import Counter
from decimal import Decimal

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:      # its sibling, never ahead of the user's modules
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import carlegid_arrays  # noqa: E402
import carlegid_spss  # noqa: E402,F401
from carlegid_arrays import ARRAY_SUFFIXES, ARROW_SUFFIXES, ArrayData  # noqa: E402,F401

from carlegid_data_common import (  # noqa: E402,F401
    CELL_CHARS, DESCRIBE_FREQUENCIES, DESCRIBE_LABELS, DESCRIBE_ROWS, DESCRIBE_VARIABLES, CARLEGID_OBJECTS_NOTE,
    CARLEGID_PROGRAM_NOTE, MATLAB_SUFFIXES, MAX_TEXT_CHARS, R_SUFFIXES, R_TIMEOUT_S, SAS_SUFFIXES, SPSS_SUFFIXES,
    STATA_SUFFIXES, STATS_CELLS, STAT_SUFFIXES, Table, has_module, in_sandbox, number_text, short, suffix_of,
    variable_meta
)
from carlegid_data_readers import (  # noqa: E402,F401
    R_SPSS_SCRIPT, _spss_pure, _spss_pyreadstat, _spss_rscript, decode_bytes, frame_columns, is_missing, plain,
    r_missing, read_sas, read_stata, run_rscript, to_number
)
from carlegid_data_matlab_r import (  # noqa: E402,F401
    R_EXPORT_SCRIPT, R_OBJECTS_SCRIPT, array_text, describe_matlab, describe_matlab_hdf5, describe_r,
    describe_r_others, h5_char, h5_matlab_lines, h5_value, is_matlab_v73, load_matlab, load_r, matlab_class,
    matlab_object_class, matlab_python, matlab_value_lines, r_fallback_allowed, r_fallback_note, read_pyreadr
)


# -- SPSS -------------------------------------------------------------------------------------------------------

def read_spss(path: str, max_rows: int | None = None, encoding: str | None = None) -> Table:
    suffix = suffix_of(path)
    if has_module("pyreadstat"):
        try:
            return _spss_pyreadstat(path, suffix, max_rows)
        except Exception:  # noqa: BLE001 - a file pyreadstat rejects goes to the other backends
            if suffix not in (".sav", ".zsav") and not shutil.which("Rscript"):
                raise
    if suffix in (".sav", ".zsav"):
        return _spss_pure(path, max_rows, encoding)
    return _spss_rscript(path, max_rows)


def read_table(path: str, max_rows: int | None = None, encoding: str | None = None) -> Table:
    suffix = suffix_of(path)
    if suffix in SPSS_SUFFIXES:
        return read_spss(path, max_rows, encoding)
    if suffix in STATA_SUFFIXES:
        return read_stata(path, max_rows)
    if suffix in SAS_SUFFIXES:
        return read_sas(path, max_rows, encoding)
    raise ValueError(f"not a statistical table format: {suffix}")


# ---------------------------------------------------------------------------
# Description (inspect_file / summarize_document)
# ---------------------------------------------------------------------------

def stats_rows(variable_count: int) -> int:
    return max(1000, STATS_CELLS // max(1, variable_count))


def describe_table(table: Table) -> str:
    meta = table.meta
    variables = meta["variables"]
    rows_read = table.rows_read
    total = meta.get("rows")
    lines = [f"{meta['format']} (read with {meta['backend']})",
             f"Cases (rows): {total if total is not None else 'unknown'}   Variables: {len(variables)}"]
    for key, title in (("file_label", "File label"), ("weight", "Weight variable"), ("encoding", "Encoding"),
                       ("created", "Created"), ("product", "Written by")):
        if meta.get(key):
            lines.append(f"{title}: {short(meta[key], 120)}")
    if meta.get("documents"):
        lines.append("Documents: " + short(" | ".join(meta["documents"]), 400))
    if total is not None and rows_read < total:
        lines.append(f"(statistics and preview over the first {rows_read} cases)")
    for note in meta.get("notes", [])[:5]:
        lines.append(f"Note: {note}")

    lines.append("\nVariables:")
    for variable in variables[:DESCRIBE_VARIABLES]:
        lines.append("  " + variable_line(variable))
    if len(variables) > DESCRIBE_VARIABLES:
        lines.append(f"  ... and {len(variables) - DESCRIBE_VARIABLES} more variables")

    lines.append("\nFirst rows:")
    lines.append(preview_rows(table, DESCRIBE_ROWS))

    weights = table.columns.get(meta.get("weight") or "")
    lines.append("\nDescriptive statistics" + (f" (wmean = mean weighted by {meta['weight']}):" if weights else ":"))
    for variable in variables[:DESCRIBE_VARIABLES]:
        values = table.columns.get(variable["name"], [])
        lines.append("  " + statistics_line(variable, values, weights))
    lines.append("\n" + meta.get("program_note", CARLEGID_PROGRAM_NOTE))
    text = "\n".join(lines)
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[... description cut ...]"


def variable_line(variable: dict) -> str:
    parts = [variable["name"]]
    if variable.get("label"):
        parts.append(f'"{short(variable["label"], 80)}"')
    kind = variable["type"] + (f"({variable['width']})" if variable["type"] == "string" and variable.get("width") else "")
    parts.append(kind)
    if variable.get("format"):
        parts.append(f"format {variable['format']}")
    if variable.get("measure"):
        parts.append(f"measure {variable['measure']}")
    missing = [number_text(v) for v in variable.get("missing") or []]
    if variable.get("missing_range"):
        low, high = variable["missing_range"]
        missing.insert(0, f"{number_text(low)} thru {number_text(high)}")
    if missing:
        parts.append("missing " + ", ".join(missing))
    labels = variable.get("value_labels") or {}
    if labels:
        shown = [f"{number_text(k)}={short(v, 30)}" for k, v in sorted_labels(labels)[:DESCRIBE_LABELS]]
        more = f" +{len(labels) - DESCRIBE_LABELS} more" if len(labels) > DESCRIBE_LABELS else ""
        parts.append("labels {" + "; ".join(shown) + more + "}")
    return "  ".join(parts)


def sorted_labels(labels: dict) -> list:
    """Value labels in the order of their codes (numbers numerically), whatever order the file stored them in."""
    try:
        return sorted(labels.items(), key=lambda item: item[0])
    except TypeError:
        return list(labels.items())


def preview_rows(table: Table, count: int) -> str:
    names = list(table.columns)[:20]
    rows = [[cell_text(table.columns[name][index]) for name in names]
            for index in range(min(count, table.rows_read))]
    widths = [max([len(short(n, 20))] + [len(r[i]) for r in rows]) for i, n in enumerate(names)]
    header = "  ".join(short(n, 20).ljust(w) for n, w in zip(names, widths))
    body = ["  ".join(c.ljust(w) for c, w in zip(row, widths)) for row in rows]
    more = f"\n  ({len(table.columns) - 20} more columns not shown)" if len(table.columns) > 20 else ""
    return "\n".join([header, *body]) + more if names else "(no columns)"


def cell_text(value) -> str:
    if value is None:
        return "."
    if isinstance(value, str) and value == "":
        return "(empty)"
    if hasattr(value, "isoformat"):
        text = value.isoformat(sep=" ") if hasattr(value, "hour") else value.isoformat()
        return text[:-9] if text.endswith(" 00:00:00") else text
    return short(number_text(value) if isinstance(value, float) else value, CELL_CHARS)


def statistics_line(variable: dict, values: list, weights: list | None = None) -> str:
    name = variable["name"]
    labels = variable.get("value_labels") or {}
    user_missing = set(variable.get("missing") or [])
    missing_range = variable.get("missing_range")

    # Nested cells (Parquet / Arrow lists, structs, maps) are counted by their text: a list cannot be a key
    values = [value if hashable(value) else cell_text(value) for value in values]

    def valid(value) -> bool:
        if value is None or value in user_missing:
            return False
        if missing_range and isinstance(value, (int, float)):
            return not (missing_range[0] <= value <= missing_range[1])
        return True

    present = [v for v in values if valid(v)]
    missing_count = len(values) - len(present)
    if variable["type"] == "date" or (present and all(hasattr(v, "isoformat") for v in present[:50])):
        dates = [v for v in present if hasattr(v, "isoformat")]
        span = f" min={cell_text(min(dates))} max={cell_text(max(dates))}" if dates else ""
        return f"{name}: n={len(dates)}{span} missing={missing_count}"
    numeric = [float(v) for v in present if finite_number(v)]
    # NaN / inf in a float column (written by DuckDB, NumPy...): left out of the statistics and counted, the column
    # stays numeric instead of turning into a frequency table
    nonfinite = sum(1 for v in present if isinstance(v, float) and not math.isfinite(v))
    categorical = labels or variable.get("measure") in {"nominal", "ordinal"} or len(numeric) + nonfinite < len(present)
    if not categorical and numeric:
        count = len(numeric)
        mean, sd = mean_sd(numeric)
        return (f"{name}: n={count} mean={mean:.4g} sd={sd:.4g} min={number_text(min(numeric))} "
                f"max={number_text(max(numeric))} missing={missing_count}"
                + (f" non-finite={nonfinite}" if nonfinite else "") + weighted_mean(values, weights, valid))
    counter = Counter(present)
    if len(present) > 20 and len(counter) > len(present) // 2 and not labels:
        return f"{name}: n={len(present)} missing={missing_count} distinct={len(counter)} (free text / identifiers)"
    shown = []
    for value, frequency in counter.most_common(DESCRIBE_FREQUENCIES):
        label = labels.get(value)
        shown.append(f"{short(cell_text(value), 30)}{' (' + short(label, 30) + ')' if label else ''}: {frequency}")
    more = f"; {len(counter) - DESCRIBE_FREQUENCIES} more values" if len(counter) > DESCRIBE_FREQUENCIES else ""
    return f"{name}: n={len(present)} missing={missing_count} frequencies " + "; ".join(shown) + more


def hashable(value) -> bool:
    try:
        hash(value)
    except TypeError:
        return False
    return True


def finite_number(value) -> bool:
    """An int, float or Decimal (Parquet / Arrow decimal columns) that is finite; never a bool."""
    if isinstance(value, Decimal):
        return value.is_finite()
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def mean_sd(numeric: list[float]) -> tuple[float, float]:
    """Mean and sample standard deviation of finite numbers; values near the float limit (1e300 in a SAS column)
    are scaled by the largest magnitude instead of overflowing (the plain formula is kept for every other column)."""
    count = len(numeric)
    try:
        mean = sum(numeric) / count
        sd = math.sqrt(sum((v - mean) ** 2 for v in numeric) / (count - 1)) if count > 1 else 0.0
        if math.isfinite(mean) and math.isfinite(sd):
            return mean, sd
    except OverflowError:
        pass
    scale = max(abs(v) for v in numeric)
    scaled = [v / scale for v in numeric]
    mean = sum(scaled) / count
    sd = math.sqrt(sum((v - mean) ** 2 for v in scaled) / (count - 1)) if count > 1 else 0.0
    return mean * scale, sd * scale


def weighted_mean(values: list, weights: list | None, valid) -> str:
    """ wmean=... over the valid values with a positive weight (SPSS cases are weighted by the weight variable)."""
    if not weights:
        return ""
    total = weighted = 0.0
    for value, weight in zip(values, weights):
        if valid(value) and isinstance(value, (int, float)) and isinstance(weight, (int, float)) \
                and math.isfinite(value) and math.isfinite(weight) and weight > 0:
            total += weight
            weighted += weight * value
    return f" wmean={weighted / total:.4g}" if total else ""


def describe_stat_file(path: str) -> str:
    """Text description of an SPSS / Stata / SAS file (bounded)."""
    meta_only = read_table(path, max_rows=0) if suffix_of(path) in (".sav", ".zsav") and not has_module("pyreadstat") \
        else None
    count = len(meta_only.meta["variables"]) if meta_only else 0
    table = read_table(path, max_rows=stats_rows(count or 50))
    return describe_table(table)


# -- MATLAB -----------------------------------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def describe(path: str) -> str:
    """The text inspect_file shows for a statistical / MATLAB / R file."""
    suffix = suffix_of(path)
    if suffix in STAT_SUFFIXES:
        return describe_stat_file(path)
    if suffix in MATLAB_SUFFIXES:
        return describe_matlab(path)
    if suffix in R_SUFFIXES:
        return describe_r(path)
    if suffix in ARROW_SUFFIXES:
        return carlegid_arrays.describe_arrow(path, stats_rows, Table, describe_table)
    if suffix in ARRAY_SUFFIXES:
        return carlegid_arrays.describe_arrays(path)
    raise ValueError(f"unsupported format: {suffix}")


def load(path: str, *, user_missing: bool = False, max_rows: int | None = None, encoding: str | None = None,
         columns: list[str] | None = None, variables: list[str] | None = None, decode: bool = True):
    """
    SPSS/Stata/SAS: a pandas DataFrame (codes, not labels) with df.attrs["carlegid"] = metadata (variable labels,
    value labels, formats, missing-value definitions, measurement level, weight, file label). user_missing=False:
    user-defined missing values become NaN. Date formats become datetimes.
    MATLAB .mat: dict name -> value (arrays; structs as dicts; cells as lists). R: DataFrame (.rds) or dict.
    Parquet / Feather / Arrow: a DataFrame (columns = the ones to read, max_rows = the first rows only).
    NetCDF / HDF5: an ArrayData (variables = the names to read; decode=True: _FillValue / missing_value -> NaN and
    scale_factor / add_offset applied, as CF readers do).
    """
    suffix = suffix_of(path)
    if suffix in ARROW_SUFFIXES:
        return carlegid_arrays.load_arrow(path, max_rows=max_rows, columns=columns)
    if suffix in ARRAY_SUFFIXES:
        return carlegid_arrays.load_arrays(path, decode=decode, names=variables)
    if suffix in MATLAB_SUFFIXES:
        return load_matlab(path)
    if suffix in R_SUFFIXES:
        return load_r(path)
    import pandas as pd
    table = read_table(path, max_rows=max_rows, encoding=encoding)
    frame = pd.DataFrame(table.columns)
    for variable in table.meta["variables"]:
        name = variable["name"]
        if name not in frame.columns:
            continue
        if not user_missing and (variable["missing"] or variable["missing_range"]):
            column = frame[name]
            mask = column.isin(variable["missing"])
            if variable["missing_range"] and variable["type"] == "numeric":
                low, high = variable["missing_range"]
                mask |= column.between(low, high)
            frame[name] = column.mask(mask)
        if variable["type"] == "date":
            frame[name] = pd.to_datetime(frame[name])
    frame.attrs["carlegid"] = table.meta
    return frame


def save(data, path: str, *, compression: str | None = None, overwrite: bool = False) -> str:
    """
    Writes data to path, the format from the extension; returns the path. An existing file is never replaced unless
    overwrite=True (FileExistsError: choose another name); the file appears whole or not at all (written to a hidden
    temporary file in the same folder, then moved into place), so a failed write leaves nothing half-written.
      .parquet .pq / .feather .arrow .ipc / .arrows   a DataFrame, a pyarrow Table or a dict of columns (pyarrow)
      .csv                                            a DataFrame or a dict of columns (UTF-8, no index)
      .nc .nc3 .cdf .netcdf                           NetCDF 3 64-bit offset (scipy): a dict of arrays, a DataFrame
                                                      (dimension 'index') or the ArrayData of load() (dims, attributes)
      .nc4                                            NetCDF 4 layout in HDF5 (h5py dimension scales)
      .h5 .hdf5 .he5 .hdf                             HDF5 (h5py): nested dicts become groups
    """
    suffix = suffix_of(path)
    if suffix != ".csv" and suffix not in ARROW_SUFFIXES and suffix not in ARRAY_SUFFIXES:
        raise ValueError(f"save() writes .parquet .feather .arrow .arrows .csv .nc .nc4 .h5, not {suffix}")
    if os.path.exists(path) and not overwrite:
        raise FileExistsError(f"{path} exists: save() never replaces a file (another name, or overwrite=True)")
    temporary = temporary_beside(path)
    try:
        if suffix == ".csv":
            import pandas as pd
            frame = data if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
            json_cells(frame).to_csv(temporary, index=False, encoding="utf-8")
        elif suffix in ARROW_SUFFIXES:
            carlegid_arrays.save_arrow(data, temporary, compression=compression)
        else:
            carlegid_arrays.save_arrays(data, temporary, compression=compression)
        place_file(temporary, path, overwrite)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


NESTED = (list, tuple, dict)


def is_nested(value) -> bool:
    return isinstance(value, NESTED) or type(value).__name__ == "ndarray"


def json_ready(value):
    """A nested cell as plain JSON values: NumPy arrays and scalars as lists / numbers, map entries as pairs."""
    if isinstance(value, dict):
        return {str(key): json_ready(item) for key, item in value.items()}
    if is_nested(value):
        return [json_ready(item) for item in value]
    return value.item() if type(value).__module__ == "numpy" and hasattr(value, "item") else value


def json_cells(frame):
    """
    The frame with its nested columns (Parquet / Arrow lists, structs, maps) as JSON text, so a CSV of them is
    readable again (SQLite's json functions after edit_sqlite's Parquet import) instead of NumPy's "[0 1]".
    """
    import json

    nested = [name for name in frame.columns
              if frame[name].dtype == object and any(is_nested(v) for v in frame[name].head(50))]
    if not nested:
        return frame
    frame = frame.copy()
    for name in nested:
        frame[name] = frame[name].map(lambda v: json.dumps(json_ready(v), ensure_ascii=False, default=str)
                                      if is_nested(v) else v)
    return frame


def temporary_beside(path: str) -> str:
    """A new empty hidden file next to path (same file system, so the final move is atomic), created with the
    usual permissions (mkstemp's 0600 would make the saved file private)."""
    import secrets
    folder = os.path.dirname(os.path.abspath(path))
    while True:
        candidate = os.path.join(folder, f".carlegid_save_{secrets.token_hex(6)}{suffix_of(path)}")
        try:
            os.close(os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
            return candidate
        except FileExistsError:
            continue


def place_file(temporary: str, path: str, overwrite: bool) -> None:
    """Moves a finished temporary file to path: os.replace when replacing is allowed, else a hard link, which fails
    when path exists (no window in which a file created meanwhile is overwritten)."""
    if overwrite:
        os.replace(temporary, path)
        return
    try:
        os.link(temporary, path)
    except FileExistsError:
        raise FileExistsError(f"{path} appeared while it was written: not replaced") from None
    except OSError:                                    # no hard links here (FAT, some network shares)
        if os.path.exists(path):
            raise FileExistsError(f"{path} appeared while it was written: not replaced") from None
        os.rename(temporary, path)


def metadata(frame) -> dict:
    """The metadata load() attached to a DataFrame."""
    return dict(getattr(frame, "attrs", {}).get("carlegid", {}))


def apply_labels(frame):
    """A copy with every labelled column's codes replaced by their value labels (pandas categoricals)."""
    import pandas as pd
    result = frame.copy()
    for variable in metadata(frame).get("variables", []):
        labels = variable.get("value_labels") or {}
        name = variable["name"]
        if labels and name in result.columns:
            mapped = result[name].map(lambda v, labels=labels: labels.get(v, v) if not is_missing(v) else v)
            order = list(dict.fromkeys([*labels.values(), *[v for v in mapped.dropna().unique()]]))
            result[name] = pd.Categorical(mapped, categories=order)
    return result


def variable_labels(frame) -> dict:
    """name -> variable label."""
    return {v["name"]: v.get("label", "") for v in metadata(frame).get("variables", [])}


def value_labels(frame) -> dict:
    """name -> {code: label} for the labelled variables."""
    return {v["name"]: v["value_labels"] for v in metadata(frame).get("variables", []) if v.get("value_labels")}
