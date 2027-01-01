"""The SocialReadDataTool tool."""

from __future__ import annotations

import math
from collections import Counter

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import (
    OFFLINE_READ, TABLE_PATH, _SocialTool, _existing, _json, _names, name_list)


def variable_summary(name: str, values: list, meta: dict | None = None, top: int = 10) -> dict:
    """What social_read_data reports for one variable (computed from the values read)."""
    from engine.domains.humanities.social_science.factorial import _number

    meta = meta or {}
    valid = [v for v in values if v is not None and str(v).strip() != ""]
    numbers = [n for n in (_number(v) for v in valid) if n is not None]
    row = {"name": name, "label": meta.get("label") or "", "valid": len(valid), "missing": len(values) - len(valid),
           "distinct": len({str(v) for v in valid})}
    labels = meta.get("value_labels") or {}
    if labels:
        row["value_labels"] = dict(list(labels.items())[:25])
    if meta.get("missing"):
        row["missing_codes"] = meta["missing"]
    if valid and len(numbers) >= 0.9 * len(valid) and (row["distinct"] > 12 or not labels):
        ordered = sorted(numbers)
        mean = sum(numbers) / len(numbers)
        sd = math.sqrt(sum((x - mean) ** 2 for x in numbers) / (len(numbers) - 1)) if len(numbers) > 1 else 0.0
        middle = len(ordered) // 2
        median = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
        row.update({"type": "numeric", "mean": round(mean, 4), "sd": round(sd, 4), "min": ordered[0],
                    "median": median, "max": ordered[-1]})
    if "type" not in row or row["distinct"] <= 12:
        counts = Counter(str(v) for v in valid)
        row.setdefault("type", "categorical")
        row["frequencies"] = [{"value": value, "label": labels.get(value, ""), "n": n,
                               "percent": round(100 * n / len(valid), 2)} for value, n in counts.most_common(top)]
    return row


class SocialReadDataTool(_SocialTool):
    name = "social_read_data"
    read_only = True
    description = ("Reads a data table: SPSS .sav/.zsav/.por, Stata .dta, SAS .sas7bdat/.xpt, R .rds, Excel, ODS, "
                   "CSV/TSV. Returns each variable with its label, value labels, missing codes and computed "
                   "frequencies or mean / sd / median (computed by CarlEgid's code; up to socialscience.max_rows "
                   "rows read, 150 variables listed). labels=true shows value labels instead of codes. Changes "
                   "nothing; social_export converts a table.")
    input_schema = {"type": "object", "properties": {
        "path": TABLE_PATH,
        "variables": name_list("Only these variables (unset: all)"),
        "labels": {"type": "boolean", "default": False, "description": "Value labels instead of codes"}},
        "required": ["path"]}
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import data

        dataset = await data.load(_existing(arguments, context), context, labels=bool(arguments.get("labels")))
        wanted = _names(arguments.get("variables")) or list(dataset.columns)
        unknown = [n for n in wanted if n not in dataset.columns]
        if unknown:
            return ToolResult.failure(f"unknown variables: {', '.join(unknown)}; available: "
                                      f"{', '.join(list(dataset.columns)[:80])}")
        metas = {v.get("name"): v for v in dataset.variables}
        rows = [variable_summary(name, dataset.columns[name], metas.get(name)) for name in wanted[:150]]
        return ToolResult(_json({**dataset.summary(), "variables_listed": len(rows), "variables": rows}))
