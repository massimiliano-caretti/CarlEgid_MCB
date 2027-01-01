"""
Tables for the social-science agent, read / written in the AGENT's Python (pandas, pyreadstat...) and handed to the
engine as JSON on one marked line. Run by engine/domains/humanities/social_science/data.py inside the sandbox (network off).

    python socialscience_data.py read  <path> <max_rows> <labels 0|1>
    python socialscience_data.py write <request.json>      {"path", "columns", "variables": [{name, label,
                                                            value_labels}], "format": "sav|zsav|por|dta"}

read: SPSS / Stata / SAS through carlegid_data (labels, formats, missing values kept in "variables"); R .rds through
carlegid_data.load; Excel / ODS through pandas. labels=1 replaces the codes by their value labels (what an MCA wants).
The file is untrusted data: only parsed, never executed.
"""

from __future__ import annotations

import json
import math
import os
import sys

MARKER = "@@CARLEGID_SOCIAL@@"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.join(HERE, "pylib"))


def plain(value):
    if value is None:
        return None
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            value = value.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def _labelled(columns: dict, variables: list) -> dict:
    labels = {v["name"]: v.get("value_labels") or {} for v in variables}
    result = {}
    for name, values in columns.items():
        mapping = {str(plain(k)): text for k, text in labels.get(name, {}).items()}
        if not mapping:
            result[name] = values
            continue
        out = []
        for value in values:
            key = str(plain(value))
            if key not in mapping and isinstance(value, float) and value.is_integer():
                key = str(int(value))
            out.append(mapping.get(key, value))
        result[name] = out
    return result


def read(path: str, max_rows: int, labels: bool) -> dict:
    import carlegid_data

    suffix = carlegid_data.suffix_of(path)
    if suffix in carlegid_data.STAT_SUFFIXES:
        table = carlegid_data.read_table(path, max_rows=max_rows or None)
        meta, columns = table.meta, table.columns
        variables = [{k: plain(v) if not isinstance(v, (dict, list)) else v for k, v in var.items()}
                     for var in meta["variables"]]
        for var in variables:
            var["value_labels"] = {str(plain(k)): str(v) for k, v in (var.get("value_labels") or {}).items()}
            var["missing"] = [plain(m) for m in var.get("missing") or []]
        columns = {name: [plain(v) for v in values] for name, values in columns.items()}
        if labels:
            columns = _labelled(columns, variables)
        return {"format": meta.get("format"), "backend": meta.get("backend"), "rows": meta.get("rows"),
                "file_label": meta.get("file_label") or "", "variables": variables, "columns": columns}
    import pandas as pd

    if suffix in (".rds",):
        frame = carlegid_data.load(path)
        if not isinstance(frame, pd.DataFrame):
            raise ValueError("the .rds file does not hold a data frame")
        backend = "pyreadr / R"
    elif suffix in (".xlsx", ".xlsm", ".xls", ".ods"):
        frame = pd.read_excel(path, nrows=max_rows or None)
        backend = f"pandas {pd.__version__} read_excel"
    else:
        raise ValueError(f"format not supported here: {suffix}")
    rows = len(frame)
    if max_rows:
        frame = frame.head(max_rows)
    columns = {str(name): [plain(v) for v in frame[name].tolist()] for name in frame.columns}
    variables = [{"name": str(name), "label": "", "value_labels": {}, "missing": []} for name in frame.columns]
    return {"format": suffix, "backend": backend, "rows": rows, "file_label": "", "variables": variables,
            "columns": columns}


def write(request: dict) -> dict:
    import pandas as pd
    import pyreadstat

    frame = pd.DataFrame(request["columns"])
    variables = {v["name"]: v for v in request.get("variables") or []}
    column_labels = [variables.get(name, {}).get("label") or None for name in frame.columns]
    value_labels = {}
    for name in frame.columns:
        mapping = variables.get(name, {}).get("value_labels") or {}
        if mapping:
            value_labels[name] = {(float(k) if str(k).replace(".", "", 1).lstrip("-").isdigit() else k): v
                                  for k, v in mapping.items()}
    path, kind = request["path"], request.get("format", "sav")
    if kind in ("sav", "zsav"):
        pyreadstat.write_sav(frame, path, column_labels=column_labels, variable_value_labels=value_labels or None,
                             compress=kind == "zsav")
    elif kind == "por":
        pyreadstat.write_por(frame, path, column_labels=column_labels)
    elif kind == "dta":
        pyreadstat.write_dta(frame, path, column_labels=column_labels, variable_value_labels=value_labels or None)
    else:
        raise ValueError(f"unknown output format {kind}")
    return {"path": path, "rows": len(frame), "variables": len(frame.columns)}


def main() -> None:
    action = sys.argv[1]
    try:
        if action == "read":
            answer = read(sys.argv[2], int(sys.argv[3]), sys.argv[4] == "1")
        elif action == "write":
            with open(sys.argv[2], encoding="utf-8") as handle:
                answer = write(json.load(handle))
        else:
            raise ValueError(f"unknown action {action}")
        print(MARKER + json.dumps({"ok": True, **answer}, ensure_ascii=False))
    except ModuleNotFoundError as exc:
        print(MARKER + json.dumps({"ok": False, "missing": exc.name, "error": str(exc)}))
    except Exception as exc:  # noqa: BLE001 - the engine receives a readable message instead of a traceback
        print(MARKER + json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))


if __name__ == "__main__":
    main()
