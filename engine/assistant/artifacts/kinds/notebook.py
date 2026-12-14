"""
The notebook kind (visible name "CodiCEBook"): a Jupyter notebook kept as a plain notebook.ipynb, read, edited and
commented in the page; it runs nothing (docs/ARTIFACTS.md §5, "notebook"). The file stays the one source of truth:
saved untouched it is the same bytes, and an edited one keeps every untouched cell byte for byte (engine/formats/
ipynb.py split, the page writes back only what changed).

  notebook.ipynb  the source: nbformat 4, one language (metadata.kernelspec: Python, Julia or R)
  render          {"index.html": the page, the notebook kept}: the cells' exact text, the kernel and the layout in a
                  JSON island; assets/notebook*.js draw the cells (code highlighted, Markdown with its mathematics,
                  the stored outputs) and edit them; without a script the cells' sources are shown as text
  validate        a notebook ipynb.parse accepts, within MAX_NOTEBOOK_BYTES (the page carries it once more)
  EXPORTS         html (the page, standalone), ipynb (the file as it is), script (.py / .jl / .r, "# %%" cells)
The stored outputs are what the file contains: the page says so and never presents them as results CarlEgid
produced or checked.
"""

from __future__ import annotations

import hashlib
import json
from html import escape

from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, kept_sources,
                                                   size_problems, slug, text_of)
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.formats import ipynb

ENTRY = "notebook.ipynb"
MAX_NOTEBOOK_BYTES = 12 * 1024 * 1024        # the page carries the notebook again (16 MB per file in the store)
CAPABILITIES = {"comments": True, "storage": True, "viewer": True}   # comments on a cell, the unsaved draft, who edits
SCRIPT_EXTENSIONS = {"python": "py", "julia": "jl", "r": "r"}


def read(source: Source) -> tuple[ipynb.Notebook | None, list[str]]:
    if ENTRY not in source:
        return None, [f"a CodiCEBook needs {ENTRY} (a Jupyter notebook, nbformat 4)"]
    text = text_of(source, ENTRY)
    size = len(text.encode("utf-8"))
    if size > MAX_NOTEBOOK_BYTES:
        return None, [f"{ENTRY} is {size / 1048576:.1f} MB: a CodiCEBook holds at most "
                      f"{MAX_NOTEBOOK_BYTES // 1048576} MB for now"]
    try:
        return ipynb.parse(text), []
    except ipynb.NotebookError as error:
        return None, [f"{ENTRY}: {error}"]


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[1]


def payload(text: str, notebook: ipynb.Notebook) -> dict:
    """What the page reads: the cells' exact text and what lies around them, the layout, the kernel."""
    pieces = ipynb.split(text)
    found = ipynb.kernel(notebook.data)
    return {"head": pieces.head, "cells": list(pieces.cells), "separators": list(pieces.separators),
            "opening": pieces.opening, "closing": pieces.closing, "tail": pieces.tail,
            "indent": notebook.layout.indent, "newline": notebook.layout.final_newline,
            "minor": notebook.data.get("nbformat_minor", 0),
            "kernel": {"name": found.name, "display_name": found.display_name, "language": found.language},
            "language": ipynb.language_key(notebook.data),
            "digest": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]}


def _fallback(notebook: ipynb.Notebook) -> str:
    """The cells as text, shown without a script."""
    cells = []
    for cell in notebook.data["cells"]:
        source = escape(ipynb.source_text(cell))
        cells.append(f'<pre class="nb-plain">{source}</pre>' if cell.get("cell_type") == "code"
                     else f'<div class="nb-plain-text">{source}</div>')
    return "<noscript>" + "\n".join(cells) + "</noscript>"


def render_page(source: Source, title: str = "") -> str:
    text = text_of(source, ENTRY)
    notebook = ipynb.parse(text)
    found = ipynb.kernel(notebook.data)
    name = title.strip() or "CodiCEBook"
    body = (f'<div class="nb" data-language="{escape(ipynb.language_key(notebook.data))}">'
            f'<header class="nb-top"><p class="nb-brand">CodiCEBook</p><h1>{escape(name)}</h1>'
            f'<p class="nb-kernel">{escape(found.display_name)}</p></header>'
            f'<main class="nb-cells" id="nb-cells">{_fallback(notebook)}</main></div>'
            f'<script type="application/json" id="nb-data">'
            f'{json_island(json.dumps(payload(text, notebook), ensure_ascii=False, separators=(",", ":")))}</script>')
    return page(name, body)


def render(source: Source, title: str = "") -> Files:
    files = kept_sources(source)
    files["index.html"] = render_page(source, title).encode("utf-8")
    return files


def blank(title: str = "", language: str = "") -> dict[str, str]:
    """An empty Python notebook (the page offers Julia and R while it has no code)."""
    return {ENTRY: ipynb.blank("python")}


def script_text(text: str) -> tuple[str, str]:
    """(the extension, the notebook as a script in the "percent" format editors and Jupytext read: '# %%' cells,
    Markdown as comments)."""
    data = ipynb.parse(text).data
    extension = SCRIPT_EXTENSIONS.get(ipynb.language_key(data), "txt")
    parts = []
    for cell in data["cells"]:
        body = ipynb.source_text(cell).rstrip("\n")
        if cell.get("cell_type") == "code":
            parts.append("# %%\n" + body)
        else:
            commented = "\n".join(("# " + line).rstrip() for line in body.splitlines())
            parts.append(f"# %% [{cell.get('cell_type')}]\n{commented}")
    return extension, "\n\n".join(parts) + "\n"


def _ipynb(source: Source, title: str) -> ExportResult:
    return ExportResult(True, f"{slug(title or 'notebook')}.ipynb", "application/x-ipynb+json",
                        text_of(source, ENTRY).encode("utf-8"))


def _script(source: Source, title: str) -> ExportResult:
    extension, text = script_text(text_of(source, ENTRY))
    return ExportResult(True, f"{slug(title or 'notebook')}.{extension}", "text/plain; charset=utf-8",
                        text.encode("utf-8"))


def _html(source: Source, title: str) -> ExportResult:
    return ExportResult(True, f"{slug(title or 'notebook')}.html", "text/html; charset=utf-8",
                        render_page(source, title).encode("utf-8"))


EXPORTS = {
    "html": Export("html", "text/html; charset=utf-8", _html),
    "ipynb": Export("ipynb", "application/x-ipynb+json", _ipynb),
    "script": Export("script", "text/plain; charset=utf-8", _script),
}

KIND = Kind("notebook", ENTRY, render, validate, EXPORTS,
            "a Jupyter notebook (CodiCEBook): code, Markdown and stored outputs in a plain notebook.ipynb, read, "
            "edited and commented in the page; it runs nothing", blank=blank, capabilities=CAPABILITIES)
