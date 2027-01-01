"""
The statistical table readers of carlegid_data: SPSS backends (pure-Python carlegid_spss, pyreadstat, R foreign
through Rscript), Stata and SAS through pandas, and the value conversions they share.
"""

from __future__ import annotations

import csv
import math
import os
import shutil
import subprocess
import sys
import tempfile

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:      # its sibling, never ahead of the user's modules
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import carlegid_spss  # noqa: E402

from carlegid_data_common import R_TIMEOUT_S, Table, suffix_of, variable_meta  # noqa: E402


def _spss_pure(path: str, max_rows: int | None, encoding: str | None) -> Table:
    sav = carlegid_spss.SavFile(path, encoding=encoding)
    variables = []
    for variable in sav.variables:
        variables.append(variable_meta(
            variable.name, variable.label, "numeric" if variable.is_numeric else "string", variable.width,
            variable.print_format, variable.value_labels, variable.missing, variable.missing_range, variable.measure))
        variables[-1]["format_type"] = variable.format_type
        variables[-1]["short_name"] = variable.short_name
    columns: dict[str, list] = {v["name"]: [] for v in variables}
    names = list(columns)
    for row in sav.cases(limit=max_rows):
        for name, value in zip(names, row):
            columns[name].append(value)
    for variable in variables:                     # date formats: seconds since 1582 -> datetimes
        if variable["format_type"] in carlegid_spss.DATE_FORMATS:
            variable["type"] = "date"
            columns[variable["name"]] = [carlegid_spss.spss_datetime(v) for v in columns[variable["name"]]]
    compression = {0: "uncompressed", 1: "bytecode-compressed", 2: "zlib-compressed"}[sav.compression]
    meta = {"format": f"SPSS system file ({compression})", "backend": "carlegid_spss (pure Python)",
            "rows": sav.case_count, "file_label": sav.file_label, "weight": sav.weight, "encoding": sav.encoding,
            "created": sav.created, "product": sav.product, "documents": sav.documents[:20],
            "notes": list(sav.warnings), "variables": variables}
    return Table(meta, columns)


def _spss_pyreadstat(path: str, suffix: str, max_rows: int | None) -> Table:
    import pyreadstat
    reader = pyreadstat.read_por if suffix == ".por" else pyreadstat.read_sav
    frame, info = reader(path, user_missing=True, row_limit=max_rows or 0)
    labels = dict(zip(info.column_names, info.column_labels or [None] * len(info.column_names)))
    ranges = getattr(info, "missing_ranges", {}) or {}
    user_values = getattr(info, "missing_user_values", {}) or {}
    variables = []
    for name in info.column_names:
        original = (getattr(info, "original_variable_types", {}) or {}).get(name, "")
        kind = "string" if str(original).startswith("A") else "numeric"
        missing, missing_range = list(user_values.get(name, []) or []), None
        for entry in ranges.get(name, []) or []:
            low, high = entry.get("lo"), entry.get("hi")
            if low == high:
                missing.append(low)
            else:
                missing_range = (low, high)
        variables.append(variable_meta(name, labels.get(name), kind, 0, original,
                                       (info.variable_value_labels or {}).get(name, {}), missing, missing_range,
                                       (getattr(info, "variable_measure", {}) or {}).get(name)))
    meta = {"format": "SPSS portable file" if suffix == ".por" else "SPSS system file", "backend": "pyreadstat",
            "rows": getattr(info, "number_rows", None), "file_label": getattr(info, "file_label", "") or "",
            "weight": None, "encoding": getattr(info, "file_encoding", None), "notes": [], "variables": variables}
    return Table(meta, frame_columns(frame))


R_SPSS_SCRIPT = r"""
args <- commandArgs(trailingOnly = TRUE)
suppressPackageStartupMessages(library(foreign))
d <- suppressWarnings(read.spss(args[1], to.data.frame = FALSE, use.value.labels = FALSE, use.missings = FALSE,
                                reencode = TRUE))
clean <- function(x) gsub("[\t\r\n]", " ", as.character(x))
con <- file(args[2], "w", encoding = "UTF-8")
labels <- attr(d, "variable.labels")
miss <- attr(d, "missings")
n <- if (length(d)) length(d[[1]]) else 0
writeLines(paste("N", n, sep = "\t"), con)
for (v in names(d)) {
  x <- d[[v]]
  lab <- if (!is.null(labels) && !is.na(labels[v])) labels[v] else ""
  writeLines(paste("V", clean(v), if (is.numeric(x)) "numeric" else "string", clean(lab), sep = "\t"), con)
  vl <- attr(x, "value.labels")
  if (!is.null(vl)) for (i in seq_along(vl)) writeLines(paste("L", clean(v), clean(vl[[i]]), clean(names(vl)[i]), sep = "\t"), con)
  m <- miss[[v]]
  if (!is.null(m) && !is.null(m$type) && m$type != "none")
    writeLines(paste("M", clean(v), m$type, paste(clean(m$value), collapse = ";"), sep = "\t"), con)
}
close(con)
df <- as.data.frame(lapply(d, function(x) { attributes(x) <- NULL; x }), stringsAsFactors = FALSE, optional = TRUE)
limit <- as.integer(args[4])
if (limit > 0 && nrow(df) > limit) df <- df[seq_len(limit), , drop = FALSE]
write.csv(df, args[3], row.names = FALSE, fileEncoding = "UTF-8", na = "")
"""


def run_rscript(script: str, arguments: list[str], timeout: float = R_TIMEOUT_S) -> None:
    """Runs a fixed R program of this module (never code from the file) with --vanilla and a time limit."""
    program = shutil.which("Rscript")
    if not program:
        raise RuntimeError("Rscript is not installed (R is needed for this file: install R, or pyreadstat for SPSS)")
    with tempfile.TemporaryDirectory(prefix="carlegid_r_") as folder:
        source = os.path.join(folder, "read.R")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(script)
        done = subprocess.run([program, "--vanilla", source, *arguments], capture_output=True, text=True,
                              timeout=timeout, errors="replace")
    if done.returncode != 0:
        raise RuntimeError(f"Rscript failed: {(done.stderr or done.stdout).strip()[-600:]}")


def _spss_rscript(path: str, max_rows: int | None) -> Table:
    with tempfile.TemporaryDirectory(prefix="carlegid_por_") as folder:
        meta_path, csv_path = os.path.join(folder, "meta.tsv"), os.path.join(folder, "data.csv")
        try:
            run_rscript(R_SPSS_SCRIPT, [os.path.abspath(path), meta_path, csv_path, str(max_rows or 0)])
        except RuntimeError as exc:
            raise RuntimeError(f"{exc}. SPSS portable files need pyreadstat or R with the 'foreign' package.") from exc
        rows, variables = None, {}
        with open(meta_path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                parts = line.rstrip("\n").split("\t")
                if parts[0] == "N" and len(parts) > 1:
                    rows = int(parts[1])
                elif parts[0] == "V" and len(parts) >= 4:
                    variables[parts[1]] = variable_meta(parts[1], parts[3], parts[2])
                elif parts[0] == "L" and len(parts) >= 4 and parts[1] in variables:
                    target = variables[parts[1]]
                    key = to_number(parts[2]) if target["type"] == "numeric" else parts[2]
                    target["value_labels"][key] = parts[3]
                elif parts[0] == "M" and len(parts) >= 4 and parts[1] in variables:
                    target = variables[parts[1]]
                    values = [to_number(v) if target["type"] == "numeric" else v for v in parts[3].split(";")]
                    target["missing_range"], target["missing"] = r_missing(parts[2], values)
        columns: dict[str, list] = {name: [] for name in variables}
        with open(csv_path, encoding="utf-8", errors="replace", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader, [])
            for record in reader:
                for name, cell in zip(header, record):
                    if name in columns:
                        numeric = variables[name]["type"] == "numeric"
                        columns[name].append((to_number(cell) if cell != "" else None) if numeric else cell.rstrip())
    meta = {"format": "SPSS portable file" if suffix_of(path) == ".por" else "SPSS system file",
            "backend": "R foreign::read.spss (Rscript)", "rows": rows, "file_label": "", "weight": None,
            "encoding": "utf-8", "notes": [], "variables": list(variables.values())}
    return Table(meta, columns)


def r_missing(kind: str, values: list) -> tuple[tuple | None, list]:
    """
    (missing_range, discrete missing values) from foreign::read.spss's attr "missings": "range" = (lo, hi),
    "low" = LOWEST THRU v, "high" = v THRU HIGHEST, "+1" = one more discrete value after them; "one" / "two" /
    "three" = discrete values only. ("low" / "high" with their single value were read as one discrete value.)
    """
    base, extra = (kind[:-2], True) if kind.endswith("+1") else (kind, False)
    if base == "range" and len(values) >= 2:
        return (values[0], values[1]), values[2:3] if extra else []
    if base == "low" and values:
        return (-math.inf, values[0]), values[1:2] if extra else []
    if base == "high" and values:
        return (values[0], math.inf), values[1:2] if extra else []
    return None, values


def to_number(text: str):
    try:
        return float(text)
    except (TypeError, ValueError):
        return text


# -- pandas-based formats ---------------------------------------------------------------------------------------

def frame_columns(frame) -> dict:
    """Columns of a DataFrame as lists (NaN/NaT -> None)."""
    columns = {}
    for name in frame.columns:
        values = frame[name].tolist()
        columns[str(name)] = [None if is_missing(v) else decode_bytes(v) if isinstance(v, bytes) else v
                              for v in values]
    return columns


def is_missing(value) -> bool:
    if value is None:
        return True
    try:
        return bool(value != value)                      # NaN, NaT
    except (TypeError, ValueError):
        return False


def read_stata(path: str, max_rows: int | None = None) -> Table:
    import pandas as pd
    with pd.read_stata(path, iterator=True, convert_categoricals=False, convert_missing=False) as reader:
        variable_labels = reader.variable_labels()
        value_sets = reader.value_labels()
        frame = reader.read(max_rows) if max_rows else reader.read()
        set_names = list(getattr(reader, "_lbllist", []) or [])
        formats = list(getattr(reader, "_fmtlist", []) or [])
        total = getattr(reader, "_nobs", None)
        label = reader.data_label
    variables = []
    for index, name in enumerate(frame.columns):
        set_name = set_names[index] if index < len(set_names) else ""
        labels = {plain(k): v for k, v in (value_sets.get(set_name) or value_sets.get(name) or {}).items()}
        kind = "numeric" if pd.api.types.is_numeric_dtype(frame[name]) else "string"
        variables.append(variable_meta(str(name), variable_labels.get(name, ""), kind, 0,
                                       formats[index] if index < len(formats) else "", labels))
    meta = {"format": "Stata .dta", "backend": f"pandas {pd.__version__} read_stata", "rows": total,
            "file_label": label or "", "weight": None, "encoding": None, "notes": [], "variables": variables}
    return Table(meta, frame_columns(frame))


# A .sas7bdat whose header names no encoding pandas knows (code 0, "unspecified", is common): pandas would fail with
# "unknown encoding: infer". The text is then read as UTF-8, else Windows-1252 (SAS's usual wlatin1 default, what
# ReadStat assumes), else Latin-1 (never fails).
SAS_FALLBACK_ENCODINGS = ("utf-8", "cp1252", "latin-1")


def sas7bdat_encoding_code(path: str) -> int | None:
    """The encoding code of a .sas7bdat header (byte 70), None when the file is too short to say."""
    with open(path, "rb") as handle:
        head = handle.read(71)
    return head[70] if len(head) > 70 else None


def read_sas(path: str, max_rows: int | None = None, encoding: str | None = None) -> Table:
    import pandas as pd
    xport = suffix_of(path) == ".xpt"
    notes = []
    if xport:
        candidates: list = [None]
    elif encoding:
        candidates = [encoding]
    else:
        try:
            from pandas.io.sas.sas_constants import encoding_names
        except ImportError:                       # a pandas that moved its table: let it infer
            encoding_names = None
        code = sas7bdat_encoding_code(path)
        candidates = ["infer"] if encoding_names is None or code in encoding_names else list(SAS_FALLBACK_ENCODINGS)
    for number, candidate in enumerate(candidates):
        try:
            frame, variables, total, used = _read_sas(path, xport, candidate, max_rows)
            break
        except UnicodeDecodeError:
            if number == len(candidates) - 1:
                raise
    if not xport and not encoding and candidates[0] != "infer":
        notes.append(f"the file names no known text encoding (code {code}): text read as {used}")
    if frame is None:
        frame = pd.DataFrame(columns=[v["name"] for v in variables])
    meta = {"format": "SAS XPORT" if xport else "SAS .sas7bdat", "backend": f"pandas {pd.__version__} read_sas",
            "rows": total, "file_label": "", "weight": None, "encoding": used, "notes": notes, "variables": variables
            or [variable_meta(str(c)) for c in frame.columns]}
    return Table(meta, frame_columns(frame))


def _read_sas(path: str, xport: bool, encoding: str | None, max_rows: int | None):
    """(frame, variables, total rows, encoding used) through pandas.read_sas."""
    import pandas as pd
    reader = pd.read_sas(path, format="xport" if xport else "sas7bdat", iterator=True,
                         **({} if xport else {"encoding": encoding}))
    try:
        frame = reader.read(max_rows) if max_rows else reader.read()
        variables = []
        if xport:
            total = getattr(reader, "nobs", None)
            for field in getattr(reader, "fields", []):
                name = decode_bytes(field.get("name"))
                fmt = decode_bytes(field.get("nform"))
                variables.append(variable_meta(name, decode_bytes(field.get("label")),
                                               "numeric" if field.get("ntype") == "numeric" else "string",
                                               int(field.get("field_length") or 0), fmt))
        else:
            total = getattr(reader, "row_count", None)
            for column in getattr(reader, "columns", []):
                kind = "numeric" if decode_bytes(getattr(column, "ctype", b"d")) == "d" else "string"
                variables.append(variable_meta(decode_bytes(column.name), decode_bytes(column.label), kind,
                                               int(getattr(column, "length", 0) or 0), decode_bytes(column.format)))
    finally:
        reader.close()
    used = None if xport else getattr(reader, "encoding", None) or encoding
    return frame, variables, total, used if used != "infer" else None


def plain(value):
    """A NumPy scalar as the Python number it holds (value-label keys compare and print as plain numbers)."""
    return value.item() if hasattr(value, "item") and not isinstance(value, (str, bytes)) else value


def decode_bytes(value) -> str:
    if isinstance(value, bytes):
        return value.decode("latin-1", "replace").strip()
    return "" if value is None else str(value).strip()
