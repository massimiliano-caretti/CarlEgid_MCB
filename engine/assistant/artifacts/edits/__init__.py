"""
Kind-aware edit operations of an existing artifact (docs/ARTIFACTS.md §6 "Edit operations"): what a small local model
gets right where rewriting a whole file or copying text exactly for `edits` fails (measured live, art-chat bench).

The turn note of an open artifact (chat_turn.py) shows the model the CURRENT state in the compact, numbered form the
ops address (view), and one line on how to call (HOWTO); artifact_publish applies them on the version read:

    paths = source_paths(kind, listing_paths)        # the files the ops read (slides.md, sheet.json, ...)
    text  = view(kind, files, limit, focus)          # "--- Slide 2 [content]", "row | A | B", "#3 note: ..."
    ops   = ops_from(arguments)                      # ops + the aliases slides / section / theme / cells
    changed = apply(kind, files, ops, cells)         # [{path, content}] or Problem (one short line)

  slides       slides_ops.py   add / replace / delete / move / theme / notes / layout / rename by slide number
  spreadsheet  sheet_ops.py    cells {"B3": "=..."}, add_row, insert_row / delete_row, insert_column /
                               delete_column (formulas follow), chart, format
  document     doc_ops.py      replace / add / delete / rename / move by section (number or heading)
  whiteboard   board_ops.py    add (board lines), delete / replace / color / move a thing (#n or its text)
  dashboard    dash_ops.py     add / replace / delete a chart line, title, the data file's add_row / delete_row / cells
  page, svg    html_ops.py     replace / replace_inner / add / delete ONE element by selector (#id, tag.class...)
  react, code  code_ops.py     replace / add / delete a named function, React component or class
  mermaid      mermaid_ops.py  replace / add / delete a node's line or an edge (A --> B)
  notebook     notebook_ops.py replace / add / delete a CodiCEBook cell by number (the note shows the cells numbered)
The last three (source_ops.py: SOURCE_KINDS) keep their raw source in the note: `edits` (old -> new, placed by
anchored.py, whitespace-tolerant but never ambiguous) stay their main way, the ops a targeted alternative.
Other kinds: only `edits` or the whole content.
"""

from __future__ import annotations

from typing import Any

from engine.assistant.artifacts.edits.common import Problem, op, ops_of
from engine.assistant.artifacts.edits.source_ops import SOURCE_KINDS, source_path

KINDS = ("slides", "spreadsheet", "document", "whiteboard", "dashboard")

# One line per kind for the turn note: the shape of the call and the op names, with placeholders only (a 9B model
# copied concrete example ops into its call, live 2026-11-16: "add_row Caffè,4,2" landed in an unrelated request)
ONLY = " Use only the ops the message needs; change nothing else."
HOWTO = {
    "slides": ('Give ops=[{"op": "<name>", "at": <slide number>, "text": "<content>"}]. Ops: replace (text = the '
               "slide's whole new Markdown), add (at = the slide it comes after, 0 = first), delete, move (to = its new "
               "position, or after = the slide it then follows), rename (text = the new title), notes (text = the speaker notes), theme (text = warm, dark, "
               "minimal, bold or academic; no at), layout (text = title, content, two-column, image-text, section, "
               "quote or big-number). A two-column slide: first line <!-- layout: two-column -->, then the title, the "
               "left text, a line <!-- column -->, the right text." + ONLY),
    "spreadsheet": ('Give cells={"<cell>": "<value or =formula>"} to write cells (null empties one), and ops=[{"op": '
                    '"<name>", "at": <row number or column letter>, "text": "<CSV values>"}] for rows / columns: add_row '
                    "(text = the new row as CSV, at the end), insert_row / delete_row (at = row number), insert_column / "
                    "delete_column (at = column letter), chart (type = bar, line, pie, area or scatter; range = the "
                    "cells like A1:B5, first row = names; title), format (at = a range, text = currency, percent, number "
                    "or bold). Use the row numbers and column letters shown." + ONLY),
    "document": ('Give ops=[{"op": "<name>", "at": "<the section\'s heading, copied>", "text": "<Markdown>"}]. Ops: replace '
                 "(text = the section's whole new Markdown with its heading), add (at = the section it comes after; 1 "
                 "= under the title), delete, rename (text = the new heading), move (to = the section it then follows). "
                 'For a few words: edits=[{"old": "<exact text>", "new": "<new text>"}].' + ONLY),
    "whiteboard": ('Give ops=[{"op": "<name>", "at": "<#n or the thing\'s text>", "text": "<board lines>"}]. Ops: add '
                   "(text = lines like note: <text> / note pink: <text> / box: <text> / circle: <text> / text: <text> / "
                   "arrow: <from> -> <to>; no at), delete, replace (text = its new text), color (text = yellow, pink, "
                   "blue, green, orange or purple), move (to = the thing it goes beside)." + ONLY),
    "dashboard": ('Give ops=[{"op": "<name>", "at": <chart or row number>, "text": "<chart line or CSV row>"}]. Ops: add '
                  "(text = a chart line: <type> x=<column> y=<column>[,<column>] [agg=sum] [title=<title>]; types bar, "
                  "line, area, stacked, scatter, pie, table, kpi), replace (at = chart number, text = its new chart "
                  "line), delete (at = chart number), add_row (text = a data row as CSV), delete_row (at = data row "
                  'number), rename (text = the title); cells={"<cell>": <value>} changes one data value.' + ONLY),
}


def source_paths(kind: str, paths: list[str]) -> list[str]:
    """The files of the current version the ops of `kind` read ([] for a kind without ops)."""
    names = set(paths)
    if kind == "slides":
        return ["slides.json"] if "slides.json" in names else ["slides.md"] if "slides.md" in names else []
    if kind == "spreadsheet":
        return ["sheet.json"] if "sheet.json" in names else []
    if kind == "document":
        return ["index.md"] if "index.md" in names else []
    if kind == "whiteboard":
        return ["board.json"] if "board.json" in names else []
    if kind == "dashboard":
        return sorted(path for path in names if path == "dashboard.json" or path.lower().endswith(".csv"))
    if kind in SOURCE_KINDS:
        found = source_path(kind, paths)
        return [found] if found else []
    if kind == "notebook":
        return ["notebook.ipynb"] if "notebook.ipynb" in names else []
    return []


def view(kind: str, files: dict[str, str], limit: int = 6000, focus: str = "") -> str:
    """The state the ops address, sized for the note ("" for a kind without ops or nothing to read)."""
    from engine.assistant.artifacts.edits import board_ops, dash_ops, doc_ops, sheet_ops, slides_ops
    from engine.assistant.artifacts.kinds import sheet_model

    if not files:
        return ""
    if kind == "slides":
        return slides_ops.view(files, limit)
    if kind == "spreadsheet":
        return sheet_ops.view(sheet_model.load(files.get("sheet.json", "")), limit)
    if kind == "document":               # a text without headings: the note shows the text itself (edits)
        text = files.get("index.md", "")
        return doc_ops.view(text, limit, focus) if any(section.level for section in doc_ops.sections(text)) else ""
    if kind == "whiteboard":
        from engine.assistant.artifacts.kinds import whiteboard
        return board_ops.view(whiteboard.load({whiteboard.ENTRY: files.get("board.json", "")}), limit)
    if kind == "dashboard":
        return dash_ops.view(files, limit)
    return ""


def _listed(value: Any) -> list:
    return value if isinstance(value, list) else [value] if isinstance(value, dict) else []


def ops_from(arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """The ops of a call: `ops`, plus what a model writes beside it (slides=[...], section={...}, theme="dark");
    Problem when `ops` is not a list of objects."""
    found = ops_of(arguments.get("ops"))
    found += [op(item) for item in _listed(arguments.get("slides"))]
    for item in _listed(arguments.get("section") or arguments.get("sections")):
        entry = op(item)
        entry["op"] = entry["op"] or "replace"
        found.append(entry)
    if isinstance(arguments.get("theme"), str) and arguments["theme"].strip():
        found.append({"op": "theme", "text": arguments["theme"], "at": None, "accent": arguments.get("accent")})
    for number, item in enumerate(found, 1):
        item["_n"] = number                     # the op's number in a problem's line ("op 2 (delete): ...")
    return found


def cells_of(arguments: dict[str, Any]) -> dict[str, Any] | None:
    cells = arguments.get("cells")
    if cells is None:
        return None
    if isinstance(cells, list):                 # [{"cell": "B3", "value": 2}] / [["B3", 2]]
        pairs = {}
        for item in cells:
            if isinstance(item, dict) and (item.get("cell") or item.get("at")):
                pairs[str(item.get("cell") or item.get("at"))] = item.get("value", item.get("text"))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                pairs[str(item[0])] = item[1]
        return pairs
    if not isinstance(cells, dict):
        raise Problem('cells must be an object like {"B3": "=SUM(B1:B2)"}')
    return cells


def wanted(arguments: dict[str, Any]) -> bool:
    """True when the call carries ops (or their aliases)."""
    return any(arguments.get(name) not in (None, "", [], {}) for name in
               ("ops", "cells", "slides", "section", "sections", "theme"))


def apply(kind: str, files: dict[str, str], ops: list[dict], cells: dict | None = None) -> list[dict[str, str]]:
    """The changed files [{path, content}] (Problem: why nothing can be applied)."""
    from engine.assistant.artifacts.edits import board_ops, dash_ops, doc_ops, sheet_ops, slides_ops

    if kind in SOURCE_KINDS:
        from engine.assistant.artifacts.edits import source_ops
        if cells or not ops:
            raise Problem(f"a {kind} takes ops [{{op, at, text}}] or edits [{{old, new}}], never cells")
        path = source_path(kind, list(files))
        if path is None or not isinstance(files.get(path), str):
            raise Problem(f"this {kind} has no source file the ops can change: use edits or give content")
        return [{"path": path, "content": source_ops.apply(kind, path, files[path], ops)}]
    if kind == "notebook":                      # a CodiCEBook's cells by number (notebook_ops.py)
        from engine.assistant.artifacts.edits import notebook_ops
        if cells or not isinstance(files.get(notebook_ops.ENTRY), str):
            raise Problem("a CodiCEBook takes ops [{op, at, text}] on its cells, never cells={...}")
        return [{"path": notebook_ops.ENTRY, "content": notebook_ops.apply(files[notebook_ops.ENTRY], ops)}]
    if kind not in KINDS:
        raise Problem(f"ops change slides, spreadsheet, document, whiteboard, dashboard, page, svg, react, code, "
                      f"mermaid or notebook; for a {kind} use edits [{{old, new}}] or content")
    if not ops and not cells:
        raise Problem("give ops (or cells)")
    if cells and kind not in ("spreadsheet", "dashboard"):
        raise Problem(f"cells change a spreadsheet or a dashboard's data; for a {kind} use ops")
    if kind == "slides":
        changed = slides_ops.apply(files, ops)
    elif kind == "spreadsheet":
        changed = sheet_ops.apply(files.get("sheet.json", ""), ops, cells)
    elif kind == "document":
        changed = doc_ops.apply(files.get("index.md", ""), ops)
    elif kind == "whiteboard":
        changed = board_ops.apply(files.get("board.json", ""), ops)
    else:
        changed = dash_ops.apply(files, ops, cells)
    return [{"path": path, "content": content} for path, content in changed.items()]


__all__ = ["HOWTO", "KINDS", "SOURCE_KINDS", "Problem", "apply", "cells_of", "ops_from", "source_paths", "view", "wanted"]
