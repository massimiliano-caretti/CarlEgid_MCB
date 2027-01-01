"""
Jupyter notebooks (.ipynb, nbformat 4) read and written as plain JSON, keeping the file's own layout, so a notebook
saved untouched gives back the same bytes and a changed one a small diff. No nbformat import: the checks below are the
ones that decide whether a notebook can be shown, and a refusal names the cell and the reason.

  parse(text)            Notebook(data, layout): the parsed notebook, or NotebookError with a readable reason
  problems(text)         [reason]: empty when parse accepts it
  layout_of(text)        Layout: indent (Jupyter writes 1), sorted keys when they were, the final newline
  dumps(data, layout)    the notebook as text in that layout (dumps(parse(t).data, parse(t).layout) == t for a file
                         Jupyter, VS Code or nbformat wrote)
  split(text)            Pieces: the exact text of each cell, the separators between them and what comes before and
                         after the cells list (head + cells/separators + tail == text), so a page can write back an
                         edited notebook keeping every untouched cell byte for byte
  source_text(cell)      a cell's source as one string; source_lines(text) the list form Jupyter writes
  kernel(data)           Kernel(name, display_name, language) from metadata.kernelspec / language_info
  blank(language)        the text of an empty notebook (one empty code cell) for python, julia or r
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field

CELL_TYPES = ("code", "markdown", "raw")
OUTPUT_TYPES = ("stream", "display_data", "execute_result", "error")
MAX_REASONS = 3

# The three languages of a notebook (one per notebook: metadata.kernelspec names one kernel)
KERNELS = {
    "python": {"name": "python3", "display_name": "Python 3 (ipykernel)", "language": "python",
               "info": {"name": "python", "file_extension": ".py", "mimetype": "text/x-python"}},
    "julia": {"name": "julia", "display_name": "Julia", "language": "julia",
              "info": {"name": "julia", "file_extension": ".jl", "mimetype": "application/julia"}},
    "r": {"name": "ir", "display_name": "R", "language": "R",
          "info": {"name": "R", "file_extension": ".r", "mimetype": "text/x-r-source"}},
}

_SPACE = re.compile(r"[ \t\r\n]*")
_DECODER = json.JSONDecoder()


class NotebookError(ValueError):
    """The text is not a notebook this format reads; the message says why, in words a researcher understands."""


@dataclass(frozen=True)
class Layout:
    indent: int | str | None = 1
    sort_keys: bool = True
    final_newline: bool = True


@dataclass(frozen=True)
class Notebook:
    data: dict
    layout: Layout = field(default_factory=Layout)


@dataclass(frozen=True)
class Kernel:
    name: str
    display_name: str
    language: str


@dataclass(frozen=True)
class Pieces:
    head: str                     # up to and including the "[" of the cells list
    cells: tuple[str, ...]        # the exact text of each cell
    separators: tuple[str, ...]   # between two cells (len(cells) - 1 of them)
    opening: str                  # between "[" and the first cell (the indent a new first cell takes)
    closing: str                  # between the last cell and "]"
    tail: str                     # from the "]" to the end

    def join(self, cells: list[str] | tuple[str, ...] | None = None) -> str:
        """The text with `cells` (default: the original ones) in place; new gaps take the first separator."""
        cells = self.cells if cells is None else tuple(cells)
        if not cells:
            return self.head + self.tail
        default = self.separators[0] if self.separators else "," + self.opening
        gaps = [self.separators[index] if index < len(self.separators) else default for index in range(len(cells) - 1)]
        middle = "".join(cell + gap for cell, gap in zip(cells, gaps + [""]))
        return self.head + self.opening + middle + self.closing + self.tail


# --------------------------------------------------------------------------- reading

def _reasons(data: object) -> list[str]:
    if not isinstance(data, dict):
        return ["the file is JSON but not a notebook (no top-level object)"]
    major = data.get("nbformat")
    if major is None or not isinstance(data.get("cells"), list):
        return ["the file is JSON but not a Jupyter notebook (no 'cells' list or no 'nbformat')"]
    if not isinstance(major, int) or major < 4:
        return [f"nbformat {major}: open and save it once in Jupyter to convert it to version 4"]
    if major > 4:
        return [f"nbformat {major}: only version 4 notebooks are read"]
    reasons = [] if isinstance(data.get("metadata", {}), dict) else ["'metadata' is not an object"]
    for number, cell in enumerate(data["cells"], start=1):
        reasons += [f"cell {number}: {reason}" for reason in _cell_reasons(cell)]
        if len(reasons) >= MAX_REASONS:
            break
    return reasons[:MAX_REASONS]


def _text_ok(value: object) -> bool:
    return isinstance(value, str) or (isinstance(value, list) and all(isinstance(line, str) for line in value))


def _cell_reasons(cell: object) -> list[str]:
    if not isinstance(cell, dict):
        return ["not an object"]
    kind = cell.get("cell_type")
    if kind not in CELL_TYPES:
        return [f"unknown cell type {str(kind)[:20]!r} (code, markdown or raw)"]
    reasons = [] if _text_ok(cell.get("source", "")) else ["'source' is not text"]
    if not isinstance(cell.get("metadata", {}), dict):
        reasons.append("'metadata' is not an object")
    if kind == "code":
        outputs = cell.get("outputs", [])
        if not isinstance(outputs, list) or not all(isinstance(output, dict) for output in outputs):
            reasons.append("'outputs' is not a list of objects")
    return reasons


def problems(text: str) -> list[str]:
    try:
        parse(text)
    except NotebookError as error:
        return [str(error)]
    return []


def parse(text: str) -> Notebook:
    if not isinstance(text, str) or not text.strip():
        raise NotebookError("the notebook file is empty")
    try:
        data = json.loads(text)
    except ValueError as error:
        raise NotebookError(f"not valid JSON (line {getattr(error, 'lineno', '?')}: "
                            f"{getattr(error, 'msg', str(error))})") from None
    reasons = _reasons(data)
    if reasons:
        raise NotebookError("; ".join(reasons))
    return Notebook(data, layout_of(text, data))


def layout_of(text: str, data: dict | None = None) -> Layout:
    match = re.match(r"\{\r?\n( +|\t)\"", text)
    indent: int | str | None = (match.group(1) if match.group(1) == "\t" else len(match.group(1))) if match else None
    keys = list(data.keys()) if isinstance(data, dict) else []
    return Layout(indent, keys == sorted(keys), text.endswith("\n"))


def dumps(data: dict, layout: Layout | None = None) -> str:
    layout = layout or Layout()
    text = json.dumps(data, indent=layout.indent, ensure_ascii=False, sort_keys=layout.sort_keys)
    return text + ("\n" if layout.final_newline else "")


# --------------------------------------------------------------------------- the cells' own text

def _space(text: str, index: int) -> int:
    return _SPACE.match(text, index).end()


def _expect(text: str, index: int, char: str) -> int:
    if index >= len(text) or text[index] != char:
        raise NotebookError(f"unexpected text at character {index} (expected {char!r})")
    return index + 1


def split(text: str) -> Pieces:
    """The cells' exact text (raises NotebookError for a text parse() refuses or without a cells list)."""
    index = _expect(text, _space(text, 0), "{")
    while True:
        index = _space(text, index)
        if text.startswith("}", index):
            break
        key, index = _DECODER.raw_decode(text, index)
        index = _space(text, _expect(text, _space(text, index), ":"))
        if key == "cells":
            return _cells(text, index)
        _, index = _DECODER.raw_decode(text, index)
        index = _space(text, index)
        if text.startswith(",", index):
            index += 1
    raise NotebookError("the file is JSON but not a Jupyter notebook (no 'cells' list)")


def _cells(text: str, index: int) -> Pieces:
    start = _expect(text, index, "[")
    head = text[:start]
    first = _space(text, start)
    if text.startswith("]", first):
        pad = _pad(text)
        return Pieces(head, (), (), "\n" + pad * 2 if pad is not None else "", "\n" + pad if pad is not None else "",
                      text[first:])
    cells: list[str] = []
    separators: list[str] = []
    cursor = first
    while True:
        _, end = _DECODER.raw_decode(text, cursor)
        cells.append(text[cursor:end])
        after = _space(text, end)
        if text.startswith(",", after):
            following = _space(text, after + 1)
            separators.append(text[end:following])
            cursor = following
            continue
        _expect(text, after, "]")
        return Pieces(head, tuple(cells), tuple(separators), text[start:first], text[end:after], text[after:])


def _pad(text: str) -> str | None:
    """One level of the file's indent (None: written on one line), for the gaps of a first cell in an empty list."""
    unit = layout_of(text).indent
    return None if unit is None else unit if isinstance(unit, str) else " " * unit


# --------------------------------------------------------------------------- cells and kernels

def source_text(cell: dict) -> str:
    source = cell.get("source", "")
    return "".join(source) if isinstance(source, list) else str(source or "")


def source_lines(text: str) -> list[str]:
    """The nbformat list form: lines keeping their newline, the last one without."""
    return text.splitlines(keepends=True)


def kernel(data: dict) -> Kernel:
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    spec = metadata.get("kernelspec") if isinstance(metadata.get("kernelspec"), dict) else {}
    info = metadata.get("language_info") if isinstance(metadata.get("language_info"), dict) else {}
    language = str(spec.get("language") or info.get("name") or "python")
    name = str(spec.get("name") or "")
    return Kernel(name, str(spec.get("display_name") or name or language), language)


def language_key(data: dict) -> str:
    """python, julia, r, or the notebook's own language name in lower case."""
    language = kernel(data).language.strip().lower()
    return "r" if language in ("r", "ir") else language


def blank(language: str = "python", minor: int = 5) -> str:
    """An empty notebook of `language` (python, julia, r): one empty code cell, in Jupyter's own layout."""
    chosen = KERNELS.get(str(language or "python").strip().lower(), KERNELS["python"])
    cell: dict = {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": []}
    if minor >= 5:
        cell["id"] = uuid.uuid4().hex[:8]
    data = {"cells": [cell],
            "metadata": {"kernelspec": {key: chosen[key] for key in ("display_name", "language", "name")},
                         "language_info": chosen["info"]},
            "nbformat": 4, "nbformat_minor": minor}
    return dumps(data)
