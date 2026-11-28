"""
MATLAB (.mat v4-v7 with scipy, v7.3 HDF5 with h5py) and R (.rds .rdata .rda: pyreadr, Rscript in the sandbox)
files for carlegid_data: descriptions and loading.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:      # its sibling, never ahead of the user's modules
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from carlegid_data_common import (  # noqa: E402
    CELL_CHARS, DESCRIBE_ROWS, DESCRIBE_VARIABLES, CARLEGID_OBJECTS_NOTE, MAX_TEXT_CHARS, R_TIMEOUT_S, in_sandbox,
    number_text, short, suffix_of
)
from carlegid_data_readers import run_rscript  # noqa: E402


def is_matlab_v73(path: str) -> bool:
    """v7.3 files are HDF5 (signature at 0 or after the 512-byte MATLAB header)."""
    with open(path, "rb") as handle:
        head = handle.read(520)
    signature = b"\x89HDF\r\n\x1a\n"
    return b"MATLAB 7.3" in head[:116] or head[:8] == signature or head[512:520] == signature


def describe_matlab(path: str) -> str:
    if is_matlab_v73(path):
        return "MATLAB v7.3 (HDF5)\n" + describe_matlab_hdf5(path) + "\n\n" + CARLEGID_OBJECTS_NOTE
    import scipy.io
    data = scipy.io.loadmat(path, squeeze_me=True, struct_as_record=False, mat_dtype=False)
    header = data.get("__header__", b"")
    header = header.decode("latin-1", "replace") if isinstance(header, bytes) else str(header)
    variables = {k: v for k, v in data.items() if not k.startswith("__")}
    lines = [f"MATLAB .mat ({short(header, 100)})", f"Variables: {len(variables)}"]
    budget = [400]
    for name, value in list(variables.items())[:DESCRIBE_VARIABLES]:
        lines.extend(matlab_value_lines(name, value, 1, budget))
    if len(variables) > DESCRIBE_VARIABLES:
        lines.append(f"  ... and {len(variables) - DESCRIBE_VARIABLES} more variables")
    return "\n".join(lines) + "\n\n" + CARLEGID_OBJECTS_NOTE


def matlab_value_lines(name: str, value, depth: int, budget: list) -> list[str]:
    """Readable lines for a value of scipy.io.loadmat (squeeze_me, struct_as_record=False): bounded by budget."""
    import numpy as np
    from scipy.io.matlab import mat_struct
    indent = "  " * depth
    if budget[0] <= 0:
        return []
    budget[0] -= 1
    classname = matlab_object_class(value)
    if classname is not None:
        return [f"{indent}{name}: MATLAB object{' of class ' + classname if classname else ''} (opaque: scipy cannot "
                f"decode MATLAB objects such as table/string/datetime; in MATLAB convert it with table2struct(T, "
                f"'ToScalar', true) or writetable before saving)"]
    if isinstance(value, mat_struct):
        fields = list(getattr(value, "_fieldnames", []) or [])
        lines = [f"{indent}{name}: struct with {len(fields)} fields"]
        if depth >= 4:
            return lines + [f"{indent}  (fields: {', '.join(fields[:20])})"]
        for field_name in fields[:30]:
            lines.extend(matlab_value_lines(field_name, getattr(value, field_name, None), depth + 1, budget))
        if len(fields) > 30:
            lines.append(f"{indent}  ... and {len(fields) - 30} more fields")
        return lines
    if isinstance(value, np.ndarray) and value.dtype == object:
        lines = [f"{indent}{name}: cell array {value.shape} ({value.size} cells)"]
        if value.size and isinstance(value.flat[0], mat_struct):
            lines[0] = f"{indent}{name}: struct array {value.shape}"
        if depth >= 4:
            return lines
        for index, item in enumerate(value.flat):
            if index >= 8:
                lines.append(f"{indent}  ... and {value.size - 8} more cells")
                break
            lines.extend(matlab_value_lines(f"{{{index + 1}}}", item, depth + 1, budget))
        return lines
    if isinstance(value, str):
        return [f"{indent}{name}: char '{short(value, 80)}'"]
    if isinstance(value, np.ndarray) and value.dtype.kind in "US":
        return [f"{indent}{name}: char array {value.shape} sample={short(value.ravel()[:4].tolist(), 80)}"]
    if hasattr(value, "tocsc") and hasattr(value, "nnz"):
        return [f"{indent}{name}: sparse {value.shape} {value.dtype}, {value.nnz} non-zero"]
    return [f"{indent}{name}: {array_text(value)}"]


def matlab_object_class(value) -> str | None:
    """The class name of an opaque MATLAB object as scipy returns it ("" when unknown), None for any other value."""
    import numpy as np
    from scipy.io import matlab
    opaque = getattr(matlab, "MatlabOpaque", None)
    names = value.dtype.names if isinstance(value, np.ndarray) and value.dtype.names else ()
    if not ((opaque is not None and isinstance(value, opaque)) or "_Class" in names or "s0" in names):
        return None
    for field in ("_Class", "s2"):
        if field in names:
            try:
                raw = value[field].item() if value[field].size == 1 else value[field].ravel()[0]
                return raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)
            except (TypeError, ValueError, IndexError, AttributeError):
                return ""
    return ""


def array_text(value) -> str:
    import numpy as np
    if isinstance(value, np.ndarray):
        text = f"{'logical' if value.dtype == bool else value.dtype} {value.shape}"
        if value.size and value.dtype.kind in "biufc":
            sample = np.array2string(value.ravel()[:6], precision=4, threshold=6)
            text += f" sample={sample}"
            if value.dtype.kind in "iuf" and value.size > 1:
                finite = value[np.isfinite(value)] if value.dtype.kind == "f" else value
                if finite.size:
                    text += f" min={finite.min():.4g} max={finite.max():.4g} mean={finite.mean():.4g}"
        return text
    if isinstance(value, (bool, int, float, complex)) or type(value).__module__ == "numpy":
        return f"{type(value).__name__} {short(value, 60)}"
    return f"{type(value).__name__}: {short(value, 80)}"


def describe_matlab_hdf5(path: str) -> str:
    import h5py
    lines: list[str] = []
    with h5py.File(path, "r") as handle:
        for name in list(handle.keys()):
            if name.startswith("#"):
                continue
            if len(lines) >= 300:
                lines.append("  ... (more entries)")
                break
            lines.extend(h5_matlab_lines(handle, handle[name], name, 1))
    return "\n".join(lines)


def matlab_class(obj) -> str:
    raw = obj.attrs.get("MATLAB_class", b"")
    return raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)


def h5_matlab_lines(handle, obj, name: str, depth: int) -> list[str]:
    import h5py
    indent = "  " * depth
    kind = matlab_class(obj)
    if isinstance(obj, h5py.Group):
        fields = [k for k in obj.keys() if not k.startswith("#")]
        lines = [f"{indent}{name}: {kind or 'group'} with {len(fields)} fields"]
        if depth < 4:
            for field in fields[:30]:
                lines.extend(h5_matlab_lines(handle, obj[field], field, depth + 1))
        return lines
    shape = tuple(reversed(obj.shape))                      # MATLAB is column-major
    if "MATLAB_object_decode" in obj.attrs or kind in {"table", "string", "datetime", "categorical", "timetable"}:
        return [f"{indent}{name}: MATLAB object of class '{kind}' (opaque in HDF5: convert it in MATLAB with "
                f"table2struct / cellstr / datestr before saving)"]
    if obj.attrs.get("MATLAB_empty", 0):
        return [f"{indent}{name}: empty {kind}"]
    if kind == "char":
        return [f"{indent}{name}: char '{short(h5_char(obj), 80)}'"]
    if kind == "cell":
        lines = [f"{indent}{name}: cell array {shape}"]
        if depth < 4:
            for index, reference in enumerate(obj[()].T.ravel()[:8]):
                lines.extend(h5_matlab_lines(handle, handle[reference], f"{{{index + 1}}}", depth + 1))
            if obj.size > 8:
                lines.append(f"{indent}  ... and {obj.size - 8} more cells")
        return lines
    sample = ""
    if obj.size and obj.dtype.kind in "biuf":
        flat = obj[()].ravel() if obj.size <= 1_000_000 else obj[(0,) * (len(obj.shape) - 1)][:6]
        sample = " sample=[" + ", ".join(number_text(float(v)) for v in flat[:6]) + "]"
    return [f"{indent}{name}: {'logical' if kind == 'logical' else kind or obj.dtype} {shape}{sample}"]


def h5_char(obj) -> str:
    data = obj[()]
    try:
        return "".join(chr(c) for c in data.T.ravel()[:2000])
    except (TypeError, ValueError):
        return str(data)[:200]


def load_matlab(path: str) -> dict:
    """Variables of a .mat file: arrays, structs as dicts, cells as lists of values, char as str."""
    if is_matlab_v73(path):
        import h5py
        with h5py.File(path, "r") as handle:
            return {name: h5_value(handle, handle[name]) for name in handle.keys() if not name.startswith("#")}
    import scipy.io
    data = scipy.io.loadmat(path, squeeze_me=True, struct_as_record=False)
    return {name: matlab_python(value) for name, value in data.items() if not name.startswith("__")}


def matlab_python(value):
    import numpy as np
    from scipy.io.matlab import mat_struct
    if isinstance(value, mat_struct):
        return {field: matlab_python(getattr(value, field)) for field in value._fieldnames}
    if isinstance(value, np.ndarray) and value.dtype == object:
        return [matlab_python(item) for item in value.ravel()] if value.ndim <= 1 else \
            np.vectorize(matlab_python, otypes=[object])(value)
    return value


def h5_value(handle, obj):
    import h5py
    kind = matlab_class(obj)
    if isinstance(obj, h5py.Group):
        return {key: h5_value(handle, obj[key]) for key in obj.keys() if not key.startswith("#")}
    if kind == "char":
        return h5_char(obj)
    if kind == "cell":
        return [h5_value(handle, handle[ref]) for ref in obj[()].T.ravel()]
    data = obj[()]
    if kind == "logical":
        data = data.astype(bool)
    return data.T if hasattr(data, "T") else data


# -- R ----------------------------------------------------------------------------------------------------------

# Both R programs: args[1] = the file, then (objects) the names pyreadr already read, which are skipped
R_OBJECTS_SCRIPT = r"""
args <- commandArgs(trailingOnly = TRUE)
path <- args[1]
env <- new.env()
objects <- tryCatch({ load(path, envir = env); ls(env, all.names = TRUE) },
                    error = function(e) { assign("object", readRDS(path), envir = env); "object" })
objects <- setdiff(objects, args[-1])
for (name in head(objects, 30)) {
  x <- get(name, envir = env, inherits = FALSE)
  cat("=== ", name, " (class: ", paste(class(x), collapse = ", "), ")\n", sep = "")
  out <- capture.output(str(x, max.level = 3, list.len = 20, vec.len = 4, nchar.max = 80, give.attr = FALSE))
  cat(head(out, 60), sep = "\n")
  if (length(out) > 60) cat("  ...", length(out) - 60, "more lines\n")
}
if (length(objects) > 30) cat("... and", length(objects) - 30, "more objects\n")
"""

R_EXPORT_SCRIPT = r"""
args <- commandArgs(trailingOnly = TRUE)
env <- new.env()
objects <- tryCatch({ load(args[1], envir = env); ls(env, all.names = TRUE) },
                    error = function(e) { assign("object", readRDS(args[1]), envir = env); "object" })
objects <- setdiff(objects, args[-(1:2)])
for (name in objects) {
  x <- get(name, envir = env, inherits = FALSE)
  safe <- gsub("[^A-Za-z0-9_.]", "_", name)
  if (is.data.frame(x) || (is.atomic(x) && is.null(dim(x)))) {
    write.csv(as.data.frame(x), file.path(args[2], paste0(safe, ".csv")), row.names = FALSE, fileEncoding = "UTF-8")
  } else {
    writeLines(capture.output(str(x, max.level = 4, list.len = 50)), file.path(args[2], paste0(safe, ".txt")))
  }
}
"""


def r_fallback_allowed() -> bool:
    """R itself reads the file only inside CarlEgid's sandbox (R objects can carry code that runs when touched)."""
    return in_sandbox() or os.environ.get("CARLEGID_R_FALLBACK") == "1"


def r_fallback_note() -> str:
    if not shutil.which("Rscript"):
        return "R (Rscript) is not installed for a fallback"
    return "the Rscript fallback runs only inside CarlEgid's sandbox (inspect_file / run_python)"


def read_pyreadr(path: str) -> tuple[dict, str]:
    """(objects pyreadr read, why it read nothing / failed)."""
    try:
        import pyreadr
    except ImportError:
        return {}, "pyreadr is not installed"
    try:
        result = dict(pyreadr.read_r(path))
    except Exception as exc:  # noqa: BLE001 - pyreadr cannot read every R object: the R fallback
        return {}, f"{type(exc).__name__}: {exc}"
    return result, "" if result else "no data frame, matrix or vector it can read (lists, models... are skipped)"


def describe_r(path: str) -> str:
    result, reason = read_pyreadr(path)
    lines = [f"R data (pyreadr): {len(result)} object(s)" + (f" - {reason}" if reason else "")]
    for name, frame in list(result.items())[:10]:
        lines.append(f"\nObject '{name or 'rds'}': data.frame {frame.shape[0]} rows x {frame.shape[1]} columns")
        for column in list(frame.columns)[:DESCRIBE_VARIABLES]:
            series = frame[column]
            if str(series.dtype) == "category":
                levels = [str(level) for level in series.cat.categories]
                lines.append(f"  {column}: factor with {len(levels)} levels {short(levels[:12], 160)}")
            else:
                lines.append(f"  {column}: {series.dtype}")
        if frame.shape[1] > DESCRIBE_VARIABLES:
            lines.append(f"  ... and {frame.shape[1] - DESCRIBE_VARIABLES} more columns")
        lines.append("First rows:\n" + frame.head(DESCRIBE_ROWS).to_string(max_cols=20, max_colwidth=CELL_CHARS))
        numeric = frame.select_dtypes("number")
        if numeric.shape[1]:
            lines.append("Summary:\n" + numeric.iloc[:, :20].describe().T[["count", "mean", "std", "min", "max"]]
                         .to_string())
    if len(result) > 10:
        lines.append(f"\n... and {len(result) - 10} more objects")
    # Objects pyreadr skips (lists, models, environments...): R itself, in the sandbox only
    if not result or suffix_of(path) in (".rdata", ".rda"):
        lines.append(describe_r_others(path, [n for n in result if n]))
    note = CARLEGID_OBJECTS_NOTE
    if suffix_of(path) == ".rds" and len(result) == 1:
        note = "Load it in run_python / python_session with: import carlegid_data; df = carlegid_data.load(path)"
    return "\n".join(line for line in lines if line) + "\n\n" + note


def describe_r_others(path: str, known: list[str]) -> str:
    if not (shutil.which("Rscript") and r_fallback_allowed()):
        return f"(objects pyreadr cannot read, such as lists or models, are not listed: {r_fallback_note()})"
    program = shutil.which("Rscript")
    with tempfile.TemporaryDirectory(prefix="carlegid_r_") as folder:
        source = os.path.join(folder, "objects.R")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write(R_OBJECTS_SCRIPT)
        try:
            done = subprocess.run([program, "--vanilla", source, os.path.abspath(path), *known], capture_output=True,
                                  text=True, timeout=R_TIMEOUT_S, errors="replace")
        except subprocess.TimeoutExpired:
            return f"(other R objects: Rscript stopped after {R_TIMEOUT_S}s)"
    if done.returncode != 0:
        return f"(other R objects not readable by Rscript: {(done.stderr or '').strip()[-400:]})"
    text = done.stdout.strip()
    return f"\nOther R objects (read with Rscript in the sandbox):\n{text[:MAX_TEXT_CHARS]}" if text else ""


def load_r(path: str):
    """
    R file: .rds -> its DataFrame; .RData -> dict name -> DataFrame. Objects pyreadr cannot read come from Rscript
    in the sandbox: data frames / vectors as DataFrames, other objects (lists, models) as their str() text.
    """
    result, reason = read_pyreadr(path)
    objects: dict = dict(result)
    if (not result or suffix_of(path) in (".rdata", ".rda")) and shutil.which("Rscript") and r_fallback_allowed():
        import pandas as pd
        with tempfile.TemporaryDirectory(prefix="carlegid_r_") as folder:
            run_rscript(R_EXPORT_SCRIPT, [os.path.abspath(path), folder, *[n for n in result if n]])
            for entry in sorted(os.listdir(folder)):
                stem, extension = os.path.splitext(entry)
                if extension == ".csv":
                    objects[stem] = pd.read_csv(os.path.join(folder, entry))
                elif extension == ".txt":
                    with open(os.path.join(folder, entry), encoding="utf-8", errors="replace") as handle:
                        objects[stem] = handle.read()
    elif not result:
        raise RuntimeError(f"pyreadr cannot read this R file ({reason}); {r_fallback_note()}")
    if suffix_of(path) == ".rds" and len(objects) == 1:
        return next(iter(objects.values()))
    return objects
