"""
Cell ops of a CodiCEBook (the notebook kind) for artifact_publish, so the chat's model writes its code INTO the
notebook's cells instead of copying the notebook.ipynb JSON (a cell's source is a JSON list of escaped lines: a small
local model rarely gets an `edits` old/new over it right; live 2026-12-15, a tkinter calculator was written for 20
minutes as workspace scripts and the notebook kept its broken cell).

    path = ENTRY                                  # the one file the ops change
    text = view(ipynb_text, limit)                # the cells numbered from 1, for the turn note (chat_turn.py)
    text = apply(ipynb_text, ops)                 # Problem (one short line) when an op cannot be applied

  replace  at = a cell number, text = the cell's whole new source ("type": "markdown" makes it a text cell)
  add      a new cell after cell `at` (0 = first; no at = at the end), text = its source, code unless "type" says
  delete   the cell `at`

Each op goes through runtime/notebook_cells.change (the MCP notebook_edit path): only that cell is written again, every
other byte of the file is kept, a changed code cell loses its stale outputs, and a Python cell with a syntax error is
refused before anything is written.
"""

from __future__ import annotations

from engine.assistant.artifacts.edits.common import Problem, label, number, text_of

ENTRY = "notebook.ipynb"
HOWTO = ('ops=[{"op": "replace|add|delete", "at": <cell number>, "text": "<the cell\'s whole code>"}] (add: a new '
         'cell after cell at, 0 = first; "type": "markdown" for a text cell).')
OUTPUT_CHARS = 300                 # the text shown per output in the note
OUTPUTS_SHOWN = 3


def view(text: str, limit: int = 6000) -> str:
    """The cells numbered from 1: source and a short line per output ("" when the file is not a notebook)."""
    from engine.assistant.artifacts.runtime.notebook_cells import output_line
    from engine.formats import ipynb

    try:
        data = ipynb.parse(text).data
    except (ipynb.NotebookError, ValueError, TypeError):
        return ""
    cells = data.get("cells") or []
    lines = [f"{len(cells)} cells, language {ipynb.language_key(data) or '?'}"]
    for index, cell in enumerate(cells):
        lines.append(f"--- cell {index + 1} [{cell.get('cell_type', '?')}]\n{ipynb.source_text(cell)}")
        outputs = cell.get("outputs") or [] if cell.get("cell_type") == "code" else []
        for output in outputs[:OUTPUTS_SHOWN]:
            shown = output_line(output).replace("\n", " ")
            lines.append("  > " + (shown if len(shown) <= OUTPUT_CHARS else shown[:OUTPUT_CHARS] + " ..."))
        if len(outputs) > OUTPUTS_SHOWN:
            lines.append(f"  > ... {len(outputs) - OUTPUTS_SHOWN} more outputs")
    found = "\n".join(lines)
    return found if len(found) <= limit else found[:limit] + "\n[...]"


def _type(item: dict) -> str:
    value = str(item.get("type") or item.get("cell_type") or "").strip().lower()
    return {"text": "markdown", "md": "markdown", "python": "code"}.get(value, value)


def apply(text: str, ops: list[dict]) -> str:
    """The notebook with the ops applied in order (Problem: why one cannot be; nothing is written then)."""
    from engine.assistant.artifacts.runtime.notebook_cells import CellError, change

    if not ops:
        raise Problem("give ops [{op, at, text}]")
    for item in ops:
        name, head = item.get("op"), label(item.get("_n") or 1, item)
        at = number(item.get("at"))
        try:
            if name == "replace":
                text, _ = change(text, "edit", cell=at, source=text_of(item, "the cell's code"), cell_type=_type(item))
            elif name == "add":
                source = text_of(item, "the new cell's code")
                if at == 0:
                    text, _ = change(text, "insert", cell=1, source=source, cell_type=_type(item), position="before")
                else:
                    text, _ = change(text, "insert", cell=at, source=source, cell_type=_type(item))
            elif name == "delete":
                text, _ = change(text, "delete", cell=at)
            else:
                raise Problem(f"{head}: a CodiCEBook takes replace, add or delete of a cell")
        except CellError as error:
            raise Problem(f"{head}: {error}") from None
    return text


__all__ = ["ENTRY", "HOWTO", "apply", "view"]
