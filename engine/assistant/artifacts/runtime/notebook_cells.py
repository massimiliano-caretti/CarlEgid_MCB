"""
A CodiCEBook's notebook.ipynb as an agent reads and changes it, one cell at a time (the MCP tools of
engine/integrations/mcp_notebooks.py): pure functions over the file's text, no store, no kernel.

  describe(text, first, last)   the cells numbered from 1 (type, id, source, the outputs summarised) and, for each
                                cell with outputs, WHERE they come from: run on this machine by CarlEgid (its session,
                                run and time, written in by the page or by the engine) or only stored in the file
                                (CarlEgid has not run or checked them), the page's own distinction (kinds/notebook.py)
  change(text, action, ...)     edit / insert / delete one cell: only that cell is written again, in the notebook's
                                own layout (kernel_results.cell_text, the page's notebook_model.js rules), every other
                                byte of the file stays as it was. A changed code cell loses its outputs, its count and
                                its run mark (they described other code); a Python code cell with a syntax error is
                                refused before anything is written (IPython's magics allowed), as edit_notebook does;
                                deleting the last cell is refused (only the owner empties a notebook, in the page)
  code_cells(text, first, last) the code cells of a range: (number, the page's anchor, the code), what notebook_run runs
"""

from __future__ import annotations

import json
from typing import Any

from engine.formats import ipynb

ENTRY = "notebook.ipynb"
SOURCE_CHARS = 1500                     # the source shown per cell
OUTPUT_CHARS = 1200                     # the text shown per output
ACTIONS = ("edit", "insert", "delete")
CELL_TYPES = ("code", "markdown", "raw")
STORED = "stored in the file: CarlEgid has not run or checked them"


class CellError(ValueError):
    """The requested change makes no sense for this notebook (nothing is written)."""


def anchor(cell: dict, index: int) -> str:
    """The id the page and the kernel give a cell: its own id, else its place ("cell-3")."""
    return str(cell.get("id") or f"cell-{index + 1}")


def origin(cell: dict) -> str:
    """Where a code cell's outputs come from, said in words (never presented as checked results)."""
    mark = (cell.get("metadata") or {}).get("codicebook")
    if isinstance(mark, dict) and mark.get("kernel") == "browser":
        return (f"ran in a browser on Pyodide, nothing on this machine (session {mark.get('session') or '?'}, run "
                f"{mark.get('run') or '?'}), written in by the page; a computed value is not a measurement")
    if not (isinstance(mark, dict) and mark.get("kernel") == "machine"):
        return STORED
    when = f" at {mark['finished_at']}" if mark.get("finished_at") else ""
    writer = "the engine, while no page was open" if mark.get("written_by") == "engine" else "the page"
    return (f"ran on this machine{when} (session {mark.get('session') or '?'}, run {mark.get('run') or '?'}), "
            f"written in by {writer}; a computed value is not a measurement")


def output_line(output: dict) -> str:
    """One output in a line or a few: its text cut, an error's name and value, the kinds of a rich output."""
    from engine.tools.files.notebook import output_text

    kind = output.get("output_type")
    if kind == "error":
        trace = [line for line in (output.get("traceback") or []) if isinstance(line, str)]
        return f"error {output_text(output)}" + (f" (traceback: {len(trace)} lines)" if trace else "")
    text = output_text(output).rstrip("\n")
    kinds = sorted(name for name in (output.get("data") or {}) if name != "text/plain")
    shown = text if len(text) <= OUTPUT_CHARS else text[:OUTPUT_CHARS] + f" ... ({len(text) - OUTPUT_CHARS} more characters)"
    extra = f" [{', '.join(kinds)}]" if kinds else ""
    return (shown + extra).strip() or f"[{kind}]"


def _range(count: int, first: Any, last: Any) -> tuple[int, int]:
    """1-based inclusive bounds, clamped; CellError for a range outside the notebook."""
    low = int(first) if isinstance(first, int) and first > 0 else 1
    high = int(last) if isinstance(last, int) and last > 0 else count
    if count == 0:
        return 1, 0
    if low > count:
        raise CellError(f"cell {low} does not exist: the notebook has {count} cells")
    return low, min(high, count)


def describe(text: str, first: Any = None, last: Any = None) -> str:
    notebook = ipynb.parse(text)
    data = notebook.data
    cells = data["cells"]
    low, high = _range(len(cells), first, last)
    found = ipynb.kernel(data)
    lines = [f"CodiCEBook notebook: {len(cells)} cells, language {ipynb.language_key(data)} "
             f"(kernel {found.display_name or found.name or '?'})"]
    if (low, high) != (1, len(cells)):
        lines.append(f"(cells {low}-{high} shown)")
    for index in range(low - 1, high):
        cell = cells[index]
        source = ipynb.source_text(cell)
        shown = source if len(source) <= SOURCE_CHARS else (
            source[:SOURCE_CHARS] + f"\n... ({len(source) - SOURCE_CHARS} more characters)")
        head = f"--- cell {index + 1} [{cell.get('cell_type', '?')}] id={anchor(cell, index)}"
        if cell.get("cell_type") == "code" and isinstance(cell.get("execution_count"), int):
            head += f" In[{cell['execution_count']}]"
        lines.append(head + "\n" + shown)
        outputs = cell.get("outputs") or []
        if cell.get("cell_type") == "code" and outputs:
            lines.append(f"  outputs ({origin(cell)}):")
            lines.extend("  > " + output_line(output).replace("\n", "\n    ") for output in outputs[:8])
            if len(outputs) > 8:
                lines.append(f"  > ... {len(outputs) - 8} more outputs")
    return "\n".join(lines)


def code_cells(text: str, first: Any = None, last: Any = None) -> list[tuple[int, str, str]]:
    """(number from 1, the page's anchor, the code) of the code cells in first..last."""
    cells = ipynb.parse(text).data["cells"]
    low, high = _range(len(cells), first, last)
    return [(index + 1, anchor(cells[index], index), ipynb.source_text(cells[index]))
            for index in range(low - 1, high) if cells[index].get("cell_type") == "code"]


# --------------------------------------------------------------------------- #
# Changing one cell, the other bytes kept
# --------------------------------------------------------------------------- #

def _index(cells: list[dict], cell: Any, cell_id: str) -> int:
    if cell_id:
        for index, item in enumerate(cells):
            if anchor(item, index) == cell_id:
                return index
        raise CellError(f"no cell with id '{cell_id}' (notebook_read lists the ids)")
    if not isinstance(cell, int) or not 1 <= cell <= len(cells):
        raise CellError(f"say which cell: `cell` from 1 to {len(cells)}, or `cell_id`")
    return cell - 1


def _check(data: dict, cell_type: str, source: str) -> None:
    from engine.tools.files.notebook import syntax_problem

    if cell_type == "code" and ipynb.language_key(data) == "python" and (problem := syntax_problem(source)):
        raise CellError(f"the code has a Python syntax error ({problem}): the notebook was not changed")


def _written(cell: dict, text: str) -> str:
    """The cell in the file's layout (keys sorted when the file sorts them, as Jupyter writes)."""
    from engine.assistant.artifacts.runtime.kernel_results import cell_text

    layout = ipynb.layout_of(text)
    pieces = ipynb.split(text)
    kept = dict(sorted(cell.items())) if layout.sort_keys else cell
    return cell_text(kept, layout.indent, pieces.opening)


def _join(pieces: ipynb.Pieces, texts: list[str], separators: list[str]) -> str:
    body = "".join(texts[at] + (separators[at] if at < len(separators) else "") for at in range(len(texts)))
    return pieces.head + pieces.opening + body + pieces.closing + pieces.tail


def change(text: str, action: str, cell: Any = None, cell_id: str = "", source: Any = None, cell_type: str = "",
           position: str = "after") -> tuple[str, str]:
    """(the new text, what was done in words). CellError when the change makes no sense (nothing written)."""
    from engine.tools.files.notebook import new_cell

    if action not in ACTIONS:
        raise CellError(f"unknown action {action!r}: one of {', '.join(ACTIONS)}")
    data = ipynb.parse(text).data
    pieces = ipynb.split(text)
    cells = [json.loads(raw) for raw in pieces.cells]
    texts, separators = list(pieces.cells), list(pieces.separators)
    if action == "delete":
        index = _index(cells, cell, cell_id)
        if len(cells) == 1:
            raise CellError("deleting the last cell would empty the notebook: only its owner does that, in the page")
        del texts[index]
        del separators[index if index < len(separators) else index - 1]
        return _join(pieces, texts, separators), f"cell {index + 1} deleted"
    if not isinstance(source, str):
        raise CellError("`source` (the cell's whole new text) is required")
    if cell_type and cell_type not in CELL_TYPES:
        raise CellError(f"cell_type must be one of {', '.join(CELL_TYPES)}")
    if action == "insert":
        kind = cell_type or "code"
        _check(data, kind, source)
        made = new_cell(kind, source, data)
        if cell is None and not cell_id:
            index = len(cells)
        else:
            index = _index(cells, cell, cell_id) + (0 if position == "before" else 1)
        texts.insert(index, _written(made, text))
        if len(texts) > 1:                  # one gap more, like the others (",\n  " in an indented file)
            separators.insert(min(index, len(separators)), separators[0] if separators else "," + pieces.opening)
        return _join(pieces, texts, separators), f"cell {index + 1} inserted ({kind}, id={anchor(made, index)})"
    index = _index(cells, cell, cell_id)
    target = cells[index]
    kind = cell_type or str(target.get("cell_type") or "code")
    _check(data, kind, source)
    if source == ipynb.source_text(target) and kind == target.get("cell_type"):
        return text, f"cell {index + 1} unchanged (the same text)"
    target["source"] = ipynb.source_lines(source)
    target["cell_type"] = kind
    if kind == "code":
        target["outputs"], target["execution_count"] = [], None      # they described other code
    else:
        for key in ("outputs", "execution_count"):
            target.pop(key, None)
    if isinstance(target.get("metadata"), dict):
        target["metadata"].pop("codicebook", None)                  # its run mark: that run was of other code
    texts[index] = _written(target, text)
    return _join(pieces, texts, separators), f"cell {index + 1} edited ({kind})"
