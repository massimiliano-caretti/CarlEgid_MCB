from __future__ import annotations

from typing import Sequence

from tabula.text import pad, truncate
from tabula.width import display_width


def render(rows: Sequence[Sequence[object]], headers: Sequence[str], align: Sequence[str] | None = None,
           max_width: int | None = None) -> str:
    """A boxed table: a border, the headers, a border, the rows, a border."""
    columns = len(headers)
    align = list(align or ["left"] * columns)
    cells = [[str(cell) for cell in headers]] + [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    for row in cells:
        if len(row) != columns:
            raise ValueError(f"row {row!r} has {len(row)} cells, expected {columns}")
    if max_width is not None:
        cells = [[truncate(cell, max_width) for cell in row] for row in cells]
    widths = [max(display_width(row[i]) for row in cells) for i in range(columns)]
    border = "+" + "+".join("-" * (width + 2) for width in widths) + "+"

    def line(row: list[str], header: bool = False) -> str:
        parts = [pad(cell, widths[i], "center" if header else align[i]) for i, cell in enumerate(row)]
        return "| " + " | ".join(parts) + " |"

    lines = [border, line(cells[0], header=True), border]
    lines += [line(row) for row in cells[1:]]
    lines.append(border)
    return "\n".join(lines)
