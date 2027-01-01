"""
Tables and figures of a paper made from data files, reproducibly.

latex_table()   a CSV / TSV / JSON-lines file -> a booktabs LaTeX table: the columns chosen, numbers rounded to the
                decimals asked (the rounding is done here, never by the model), the best value of a column in bold
                (max or min), a caption and a label. The values are the file's own.
figure_script() a self-contained Python script (matplotlib, Agg backend) that reads the data file and writes the
                figure as PDF (vector, for the paper) and PNG (preview). The script is KEPT next to the figure: the
                figure can be rebuilt from the data at any time. Every value written into the script is a JSON / repr
                literal, so a column name can never become code.
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

KINDS = ("line", "scatter", "bar", "errorbar")


class FigureError(ValueError):
    pass


def read_rows(path: Path) -> tuple[list[str], list[dict]]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix.lower() in (".jsonl", ".ndjson"):
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        columns = list(dict.fromkeys(k for row in rows for k in row))
        return columns, rows
    dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
    if path.suffix.lower() not in (".tsv",):
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    try:
        rows = list(reader)
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise FigureError(f"{path.name}: unreadable table ({exc})") from None
    if not reader.fieldnames:
        raise FigureError(f"{path.name}: no header row")
    return list(reader.fieldnames), rows


def _number(value) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _escape(text: str) -> str:
    return re.sub(r"([&%$#_{}])", r"\\\1", str(text))


def latex_table(path: Path, columns: list[str] | None = None, decimals: int = 2, bold: dict | None = None,
                caption: str = "", label: str = "") -> str:
    header, rows = read_rows(path)
    columns = columns or header
    unknown = [c for c in columns if c not in header]
    if unknown:
        raise FigureError(f"columns not in {path.name}: {', '.join(unknown)} (it has: {', '.join(header)})")
    best: dict[str, float] = {}
    for column, mode in (bold or {}).items():
        values = [v for v in (_number(r.get(column)) for r in rows) if v is not None]
        if column in columns and values and mode in ("max", "min"):
            best[column] = max(values) if mode == "max" else min(values)
    lines = ["\\begin{table}[t]", "\\centering"]
    if caption:
        lines.append(f"\\caption{{{_escape(caption)}}}")
    if label:
        lines.append(f"\\label{{{label}}}")
    numeric = [all(_number(r.get(c)) is not None for r in rows if str(r.get(c, "")).strip()) for c in columns]
    lines += ["\\begin{tabular}{" + "".join("r" if n else "l" for n in numeric) + "}", "\\toprule",
              " & ".join(f"\\textbf{{{_escape(c)}}}" for c in columns) + " \\\\", "\\midrule"]
    for row in rows:
        cells = []
        for column in columns:
            value = _number(row.get(column))
            if value is None:
                cells.append(_escape(row.get(column) or ""))
                continue
            shown = f"{value:.{decimals}f}"
            if column in best and abs(value - best[column]) < 1e-12:
                shown = f"\\textbf{{{shown}}}"
            cells.append(shown)
        lines.append(" & ".join(cells) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
    return "\n".join(lines) + "\n"


SCRIPT = '''"""Figure {stem}: rebuilt from {data_name} by CarlEgid's academic agent. Run: python {script_name}"""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
DATA = Path({data!r})
X = {x!r}
YS = {ys!r}
ERRORS = {errors!r}
KIND = {kind!r}
GROUP = {group!r}
LABELS = json.loads({labels!r})


def rows():
    text = DATA.read_text(encoding="utf-8-sig")
    if DATA.suffix.lower() in (".jsonl", ".ndjson"):
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    delimiter = "\\t"
    if DATA.suffix.lower() != ".tsv":
        try:
            delimiter = csv.Sniffer().sniff(text[:4096], ",;\\t").delimiter
        except csv.Error:
            delimiter = ","
    return list(csv.DictReader(text.splitlines(), delimiter=delimiter))


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


data = rows()
groups = sorted({{str(r.get(GROUP)) for r in data}}) if GROUP else [None]
fig, ax = plt.subplots(figsize=({width}, {height}))
for group in groups:
    subset = [r for r in data if GROUP is None or str(r.get(GROUP)) == group]
    xs = [number(r.get(X)) for r in subset]
    for y in YS:
        ys = [number(r.get(y)) for r in subset]
        name = " ".join(str(p) for p in (group, LABELS.get(y, y) if len(YS) > 1 or not group else None) if p)
        if KIND == "scatter":
            ax.scatter(xs, ys, label=name or None, s=14)
        elif KIND == "bar":
            ax.bar([str(x) for x in xs], ys, label=name or None)
        elif KIND == "errorbar" and ERRORS.get(y):
            ax.errorbar(xs, ys, yerr=[number(r.get(ERRORS[y])) for r in subset], label=name or None, capsize=3,
                        marker="o", markersize=3)
        else:
            ax.plot(xs, ys, label=name or None, marker="o", markersize=3)
ax.set_xlabel(LABELS.get(X, X))
ax.set_ylabel({ylabel!r})
if {logy!r}:
    ax.set_yscale("log")
ax.grid(alpha=0.3)
if len(groups) > 1 or len(YS) > 1:
    ax.legend(frameon=False)
fig.tight_layout()
fig.savefig(HERE / {pdf!r})
fig.savefig(HERE / {png!r}, dpi=300)
print("written", {pdf!r}, {png!r})
'''


def figure_script(stem: str, data: Path, x: str, ys: list[str], kind: str = "line", group: str = "",
                  errors: dict | None = None, labels: dict | None = None, ylabel: str = "", logy: bool = False,
                  width: float = 3.5, height: float = 2.6) -> str:
    if kind not in KINDS:
        raise FigureError(f"kind: one of {', '.join(KINDS)}")
    header, _ = read_rows(data)
    unknown = [c for c in [x, *ys, *(errors or {}).values(), *([group] if group else [])] if c not in header]
    if unknown:
        raise FigureError(f"columns not in {data.name}: {', '.join(unknown)} (it has: {', '.join(header)})")
    return SCRIPT.format(stem=stem, data_name=data.name, script_name=f"make_{stem}.py", data=str(data), x=x,
                         ys=list(ys), errors=dict(errors or {}), kind=kind, group=group or None,
                         labels=json.dumps(labels or {}), ylabel=ylabel or (ys[0] if len(ys) == 1 else ""),
                         logy=bool(logy), width=float(width), height=float(height), pdf=f"{stem}.pdf",
                         png=f"{stem}.png")
