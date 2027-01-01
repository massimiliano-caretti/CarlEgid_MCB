"""
Tables for the analyses: a Dataset is columns (name -> values, None = missing) + the variables' metadata (labels,
value labels, missing-value codes) + where they came from.

  CSV / TSV          read here (delimiter sniffed: ; , tab |), values kept as text (factorial.py converts numbers)
  SPSS .sav .zsav .por, Stata .dta, SAS .sas7bdat .xpt, R .rds, Excel .xlsx .xls, ODS
                     read by agent_helpers/socialscience_data.py in the agent's Python (carlegid_data, pandas,
                     pyreadstat), sandboxed, network off; labels=True gives the value labels instead of the codes
  write_csv          a dataset as CSV (SPAD imports CSV / Excel: semicolon-separated + a variable dictionary)
  write_stat_file    .sav / .zsav / .por / .dta through pyreadstat in the agent's Python
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from engine.core.service_views import SettingsView

HELPER = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "socialscience_data.py"
PYLIB = HELPER.parent / "pylib"
MARKER = "@@CARLEGID_SOCIAL@@"
TEXT_SUFFIXES = (".csv", ".tsv", ".tab")
HELPER_SUFFIXES = (".sav", ".zsav", ".por", ".dta", ".sas7bdat", ".xpt", ".rds", ".xlsx", ".xlsm", ".xls", ".ods")
STAT_WRITE_FORMATS = ("sav", "zsav", "por", "dta")


class DataError(ValueError):
    """The table could not be read / written (the message says why)."""


@dataclass
class Dataset:
    columns: dict[str, list] = field(default_factory=dict)
    variables: list[dict] = field(default_factory=list)
    source: str = ""
    format: str = ""
    backend: str = ""
    total_rows: int | None = None

    @property
    def rows(self) -> int:
        return len(next(iter(self.columns.values()))) if self.columns else 0

    def summary(self) -> dict:
        return {"source": self.source, "format": self.format, "backend": self.backend, "rows_read": self.rows,
                "rows_in_file": self.total_rows, "variables": len(self.columns)}

    def row_dicts(self) -> list[dict]:
        names = list(self.columns)
        return [{name: self.columns[name][i] for name in names} for i in range(self.rows)]


def _rows(reader):
    """The rows of a csv reader; a damaged file (a field over the csv limit, a NUL byte...) is a DataError."""
    while True:
        try:
            yield next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            raise DataError(f"unreadable table: {exc}") from None


def from_csv_text(text: str, source: str = "", max_rows: int = 0) -> Dataset:
    sample = text[:20_000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        dialect = csv.excel
    reader = _rows(csv.reader(io.StringIO(text), dialect))
    try:
        header = next(reader)
    except StopIteration as exc:
        raise DataError("empty table") from exc
    names, seen = [], set()
    for index, raw in enumerate(header):
        name = raw.strip().lstrip("﻿") or f"V{index + 1}"
        while name in seen:
            name += "_"
        seen.add(name)
        names.append(name)
    columns: dict[str, list] = {name: [] for name in names}
    total = 0
    for row in reader:
        if not any(cell.strip() for cell in row):
            continue
        total += 1
        if max_rows and total > max_rows:
            continue
        for index, name in enumerate(names):
            value = row[index].strip() if index < len(row) else ""
            columns[name].append(value if value != "" else None)
    return Dataset(columns, [{"name": n, "label": "", "value_labels": {}, "missing": []} for n in names], source,
                   "CSV" if getattr(dialect, "delimiter", ",") != "\t" else "TSV", "csv (Python)", total)


async def load(path: Path, context, *, max_rows: int = 0, labels: bool = False) -> Dataset:
    suffix = path.suffix.lower()
    if not path.is_file():
        raise DataError(f"{path} does not exist")
    max_rows = int(max_rows or _settings(context).max_rows)
    if suffix in TEXT_SUFFIXES or suffix == ".txt":
        raw = path.read_bytes()
        for encoding in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        return from_csv_text(text, str(path), max_rows)
    if suffix not in HELPER_SUFFIXES:
        raise DataError(f"table format not supported: {suffix} (CSV, TSV, Excel, ODS, SPSS, Stata, SAS, R .rds)")
    answer = await _helper(context, ["read", str(path), str(max_rows), "1" if labels else "0"], [path])
    return Dataset(answer["columns"], answer.get("variables") or [], str(path), str(answer.get("format") or suffix),
                   str(answer.get("backend") or ""), answer.get("rows"))


async def write_stat_file(dataset: Dataset, target: Path, kind: str, context) -> dict:
    if kind not in STAT_WRITE_FORMATS:
        raise DataError(f"format must be one of {', '.join(STAT_WRITE_FORMATS)}")
    request = target.with_suffix(".request.json")
    request.write_text(json.dumps({"path": str(target), "format": kind, "columns": dataset.columns,
                                   "variables": dataset.variables}, ensure_ascii=False), encoding="utf-8")
    try:
        return await _helper(context, ["write", str(request)], [request])
    finally:
        request.unlink(missing_ok=True)                 # CarlEgid's own temporary file, never a user file


def write_csv(dataset: Dataset, target: Path, delimiter: str = ";") -> Path:
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=delimiter)
        names = list(dataset.columns)
        writer.writerow(names)
        for i in range(dataset.rows):
            writer.writerow(["" if dataset.columns[n][i] is None else dataset.columns[n][i] for n in names])
    return target


def dictionary_text(dataset: Dataset) -> str:
    """The variable dictionary written next to an export (name, label, value labels, missing codes)."""
    lines = []
    for variable in dataset.variables:
        line = f"{variable['name']}\t{variable.get('label') or ''}"
        labels = variable.get("value_labels") or {}
        if labels:
            line += "\t" + "; ".join(f"{k}={v}" for k, v in labels.items())
        if variable.get("missing"):
            line += "\tmissing: " + ", ".join(str(m) for m in variable["missing"])
        lines.append(line)
    return "\n".join(lines) + "\n"


def _settings(context):
    from engine.domains.humanities.social_science.runner import settings_of

    return settings_of(context)


async def _helper(context, arguments: list[str], files: list[Path]) -> dict:
    from engine.domains.humanities.social_science.runner import run_program
    from engine.tools.code.python_session import python_prefix

    services: SettingsView = context.services
    python = Path(str(services.settings.agent.python_executable))
    run = await run_program(context, [str(python), "-I", str(HELPER), *arguments],
                            readable=[*files, HELPER.parent, python_prefix(python)], label=f"read {files[0].name}")
    for line in reversed(run.output.splitlines()):
        if line.startswith(MARKER):
            try:
                answer = json.loads(line[len(MARKER):])
            except ValueError:
                break
            if answer.get("ok"):
                return answer
            if answer.get("missing"):
                raise DataError(f"{answer['missing']} is not installed in the agent's Python environment ({python}); "
                                "ask the user to install it (pip install " + str(answer["missing"]) + " in that "
                                "environment). Detail: " + str(answer.get("error", "")))
            raise DataError(str(answer.get("error") or "not read"))
    if run.timed_out:
        raise DataError("reading the table took too long (socialscience.timeout_s)")
    raise DataError(f"the agent's Python ({python}) could not read the table (exit {run.code}): "
                    f"{run.output.strip()[-600:]}")
