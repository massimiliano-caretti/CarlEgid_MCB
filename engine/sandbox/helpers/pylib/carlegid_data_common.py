"""
Shared part of carlegid_data: the format suffixes, the bounds of a description, small helpers (module checks,
sandbox detection, short texts) and Table, a table read from a file (metadata + bounded columns, pure Python).
"""

from __future__ import annotations

import os

SPSS_SUFFIXES = (".sav", ".zsav", ".por")
STATA_SUFFIXES = (".dta",)
SAS_SUFFIXES = (".sas7bdat", ".xpt")
MATLAB_SUFFIXES = (".mat",)
R_SUFFIXES = (".rds", ".rdata", ".rda")
STAT_SUFFIXES = SPSS_SUFFIXES + STATA_SUFFIXES + SAS_SUFFIXES

DESCRIBE_ROWS = 10                 # first rows shown
DESCRIBE_VARIABLES = 60            # variables described in detail
DESCRIBE_LABELS = 12               # value labels shown per variable
DESCRIBE_FREQUENCIES = 10          # most frequent categories shown
STATS_CELLS = 2_000_000            # values read for the statistics (rows = this / variables, at least 1000)
CELL_CHARS = 40                    # characters of a cell in the preview
R_TIMEOUT_S = 120
MAX_TEXT_CHARS = 60_000

CARLEGID_PROGRAM_NOTE = ("Load it in run_python / python_session with: import carlegid_data; "
                         "df = carlegid_data.load(path)  (labels in df.attrs['carlegid'], carlegid_data.apply_labels(df))")
CARLEGID_OBJECTS_NOTE = ("Load it in run_python / python_session with: import carlegid_data; "
                         "data = carlegid_data.load(path)  (dict name -> array / DataFrame / dict / list)")


def suffix_of(path: str) -> str:
    name = os.path.basename(path).lower()
    return os.path.splitext(name)[1]


def has_module(name: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def in_sandbox() -> bool:
    """True inside CarlEgid's isolated sandbox (bubblewrap task profile or container)."""
    return os.environ.get("CARLEGID_SANDBOX", "") in {"task", "container"}


def short(value, limit: int = CELL_CHARS) -> str:
    text = str(value).replace("\n", " ").replace("\r", " ")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def number_text(value) -> str:
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else f"{value:.6g}"
    return str(value)


# ---------------------------------------------------------------------------
# A table read from a file: metadata + bounded columns (pure Python)
# ---------------------------------------------------------------------------

class Table:
    """
    meta: format, backend, rows (total when known), file_label, weight, encoding, notes, variables
          (each: name, label, type, width, format, value_labels, missing, missing_range, measure)
    columns: name -> list of values of the rows read (None = missing)
    """

    def __init__(self, meta: dict, columns: dict):
        self.meta = meta
        self.columns = columns

    @property
    def rows_read(self) -> int:
        return len(next(iter(self.columns.values()))) if self.columns else 0


def variable_meta(name, label="", kind="numeric", width=0, fmt="", value_labels=None, missing=None,
                  missing_range=None, measure=None) -> dict:
    return {"name": name, "label": label or "", "type": kind, "width": width, "format": fmt,
            "value_labels": dict(value_labels or {}), "missing": list(missing or []), "missing_range": missing_range,
            "measure": measure}
