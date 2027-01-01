"""
The notebook kind (visible name "CodiCEBook"): a Jupyter notebook kept as a plain notebook.ipynb, read, edited and
commented in the page; its Python cells run on this machine only when its owner, who allowed it, clicks Run
(the `kernel` capability, interface.notebook_kernel, off by default; docs/ARTIFACTS.md §5, "notebook"), and its Julia
and R cells too with interface.notebook_julia_r (off by default); for anybody else, and with the switch off, it runs
nothing. The file stays the one source of truth:
saved untouched it is the same bytes, and an edited one keeps every untouched cell byte for byte (engine/formats/
ipynb.py split, the page writes back only what changed).

  notebook.ipynb  the source: nbformat 4, one language (metadata.kernelspec: Python, Julia or R)
  render          {"index.html": the page, the notebook kept, marked, DOMPurify, KaTeX and its fonts, CodeMirror 6
                  under _vendor/, and the page's scripts, labels and style sheet as the kind's shared files
                  (page_code(), kind_code.py: the same for every notebook; the page carries its own data only)}:
                  the header (the kernel, always in view, and "runs nothing"), the notice that the outputs are as
                  stored, the cells' exact text in a JSON island; assets/notebook*.js draw the cells (code
                  highlighted, Markdown with its mathematics, the stored outputs) and edit them (one CodeMirror view
                  moved between cells, notebook_editor.js; notebook_life.js: save, draft, comments;
                  notebook_kernel.js: the owner's runs on this machine, streamed in, written back;
                  notebook_switch.js: the notebook's own "Run cells" switch in the header (off by default: off,
                  nothing runs and nothing is loaded; runtime/kernel_switch.py);
                  notebook_browser.js: the browser kernel, interface.notebook_browser_kernel (any viewer's cells run
                  in his own browser on the local Pyodide, nothing on this machine; the header names the kernel in
                  force, "This computer" or "In the browser (Pyodide)");
                  notebook_access.js: the network and the read-only folder he opened to it; notebook_assist.js:
                  the owner's assistant, interface.notebook_assistant, the completion model on Ctrl+Space through
                  the VS Code extension's own lib/completion.js, carried in unchanged, and a cell's code actions;
                  notebook_provenance.js: the run records, the stale marks from their dependency graph, "where this
                  came from", "run what depends on this" and "redo this", each said before a click runs it;
                  notebook_packages.js: the packages it declares, its own environment built once after the owner's
                  approval, interface.notebook_environments; notebook_widgets.js and notebook_widget_controls.js:
                  ipywidgets drawn by the page's own controls over the kernel's comms, interface.notebook_widgets,
                  and R's self-contained htmlwidgets in a closed frame);
                  without a script the cells' sources are shown as text
  validate        a notebook ipynb.parse accepts, within MAX_NOTEBOOK_BYTES (the page carries it once more)
  EXPORTS         html (the page, standalone), ipynb (the file as it is), both with the large figures of the asset
                  store back inside (with_figures), script (.py / .jl / .r, "# %%" cells)
The stored outputs are what the file contains: the page says so and never presents them as results CarlEgid
produced or checked.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterator
from functools import cache
from html import escape
from pathlib import Path

from engine.assistant.artifacts.kinds import kind_code, vendored
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_of)
from engine.assistant.artifacts.kinds.page_text import span
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import mark
from engine.formats import ipynb

ENTRY = "notebook.ipynb"
MAX_NOTEBOOK_BYTES = 12 * 1024 * 1024        # the page carries the notebook again (16 MB per file in the store)
# comments on a cell, the unsaved draft, who edits; kernel: its cells run on this machine (runtime/kernel.py: off
# unless interface.notebook_kernel is on AND the owner switched this notebook on, its Run cells switch; only he runs it)
CAPABILITIES = {"comments": True, "storage": True, "viewer": True, "kernel": True}
SCRIPT_EXTENSIONS = {"python": "py", "julia": "jl", "r": "r"}
LIBRARIES = ("marked", "dompurify", "katex")
SCRIPTS = ("applice_kit.js", "asset_address.js", "notebook_model.js", "notebook_render.js", "notebook_editor.js", "notebook.js",
           "notebook_cells.js", "notebook_find.js", "notebook_life.js", "notebook_kernel.js", "notebook_switch.js", "notebook_widget_controls.js", "notebook_widgets.js",
           "notebook_browser.js", "notebook_access.js", "notebook_assist.js",
           "notebook_provenance.js", "notebook_packages.js")
# the VS Code extension's pure completion module (no VS Code import), the same file in the page: CarlEgidCompletion
COMPLETION = Path(__file__).resolve().parents[4] / "integrations" / "vscode-carlegid" / "lib" / "completion.js"
EDITOR = "codemirror"           # the cell editor's bundle: a file of the version, fetched by the page after its first paint
LANGUAGES = (("python", "Python"), ("julia", "Julia"), ("r", "R"))
RUNS_NOTHING = mark("This CodiCEBook runs nothing: it shows and edits what the file holds.")
STORED = mark("Outputs as stored in the file: CarlEgid has not run or checked them.")
OUT_OF_ORDER = mark("These outputs were stored out of order: the cells did not run from top to bottom.")
KEYS = mark("Keys: Enter edits a cell, Esc leaves it, Shift+Enter goes to the next, A / B add a cell above / below, "
            "D D deletes it, Ctrl+S saves")
READ_ONLY = mark("Read only: the owner and the editors change this CodiCEBook")
LABELS = (
    RUNS_NOTHING, STORED, OUT_OF_ORDER, KEYS, READ_ONLY, mark("Not running"), mark("Stored output"), mark("Stored output [{n}]"),
    mark("The code changed after this output was stored"), mark("Add a code cell"), mark("Add a text cell"),
    mark("Comment on this cell"), mark("Cell {n}"), mark("Unsaved changes from your last visit"),
    mark("Show {count} more lines"), mark("Not shown: it needs a running kernel"),
    mark("Scripts in this output are not run"), mark("Switch between code and text"), mark("Cell deleted"),
    mark("Code"), mark("Text"), mark("Move up"), mark("Move down"), mark("Delete"), mark("Contents"),
    mark("Language"), mark("Restore"), mark("Discard"), mark("Write a comment"), mark("Send"), mark("Cancel"),
    mark("Write here"), mark("Show {count} more rows"), mark("Not kept ({mime}, {size}): {reason}"),
    mark("{mime}, {size}: kept as a file of this CodiCEBook, not in the notebook"),
    mark("Too large to show ({size}): kept in the notebook's folder as {file}"),
    mark("Name this CodiCEBook"), mark("Name"), mark("Saved as the file {file}"), mark("Untitled {kind}"),
    mark("Python, Julia and R notebooks are all .ipynb files: the language is written inside the file."),
)
# running on this machine (notebook_kernel.js): the owner's controls, the state in the header, each run's label
RUNS_HERE = mark("Runs on this machine only when you click Run: a sandbox with no network and no secrets, its own "
                 "folder only. A computed value is not a measurement.")
KERNEL_LABELS = (
    RUNS_HERE, mark("This machine"), mark("Starting…"), mark("Idle"), mark("Running"), mark("Run all"), mark("Stop"),
    mark("Restart"), mark("Shut down"), mark("Click again: the variables are lost"),
    mark("Memory {memory} MB · a cell stops after {minutes} min · closes after {idle} min idle"), mark("Folder"),
    mark("Shift+Enter runs a cell and goes on, Ctrl+Enter runs it, Ctrl+Shift+Enter runs every cell down to it, "
         "I I stops, 0 0 restarts"),
    mark("Run this cell"), mark("Run all above"), mark("Queued"), mark("Running · {seconds} s"),
    mark("Ran [{n}] · {seconds} s · this machine"), mark("Error [{n}] · {seconds} s · this machine"),
    mark("Stopped by the time limit"), mark("Not run: an earlier cell failed or was stopped"),
    mark("Not finished: the kernel stopped"), mark("Ran on the owner's machine [{n}], in an earlier kernel session"),
    mark("Output cut at {shown} of {total} characters: the whole text is in the notebook's folder"),
    mark("Save the whole output"), mark("Close that kernel"), mark("Lost touch with the kernel: {reason}"),
    mark("Read the file {file}, which changed after this ran"), mark("Read the file {file}, which is no longer there"),
    mark("Depends on cell {n}, which changed after this ran"), mark("Depends on cell {n}, which ran again after this ran"),
    mark("Ran on this machine [{n}] at {time}, written in by CarlEgid while no page was open"),
    mark("Julia did not stop yet: it stops a cell only where the code allocates or waits, and a tight loop inside a "
         "function never does. Restart ends it (the variables are lost)."),
)
# the notebook's Run cells switch, in the header (notebook_switch.js, notebook_kernel.js: what off means)
SWITCH_LABELS = (
    mark("Run cells"), mark("On"), mark("Off"), mark("Turn on Run cells in the header first"),
    mark("Run cells is off: nothing runs and nothing is loaded (no Python, Julia or R, no browser kernel) until you "
         "turn it on in the header."),
    mark("Turn on to run this CodiCEBook's cells: nothing loads until the first Run"),
    mark("Turn off: nothing runs, and a running kernel is shut down (its variables are lost)"),
    mark("Running cells was switched off: the kernel was shut down and its variables are lost"),
)
# what the owner opened to the notebook's kernel, in the header (notebook_access.js)
ACCESS_LABELS = (
    mark("Runs on this machine only when you click Run: a sandbox with no secrets, writing only in its own folder. The "
         "network is OPEN to this notebook: its code can send data out. A computed value is not a measurement."),
    mark("It reads {folder} and never changes it: hidden files and secret-looking names in it cannot be read."),
    mark("What this CodiCEBook may reach"), mark("Click again: the kernel shuts down"), mark("Network on"),
    mark("Network off"), mark("Close the network of this CodiCEBook"), mark("Open the network to this CodiCEBook"),
    mark("Reads {name}"), mark("No folder to read"), mark("Read-only: {path}. Click to choose another folder"),
    mark("Choose a folder this CodiCEBook may read, read-only"), mark("Remove the folder"),
    mark("Applies when the kernel restarts"),
)
# the assistant in the cells (notebook_assist.js, notebook_editor.js): where each completion comes from, said on screen
ASSIST_LABELS = (
    mark("Words of this notebook"), mark("In the kernel's memory now"),
    mark("Suggested by the model: invented, not checked"), mark("not checked"),
    mark("Invented by the model from the code around the cursor: read it before you run it. It is not what the kernel "
         "holds."), mark("Model: {model}"), mark("Ask CarlEgid about this cell"), mark("Explain"), mark("Refactor"),
    mark("Write tests"), mark("Find bugs"), mark("Fix this error"),
    mark("It goes into the chat's message box: nothing is sent until you send it."),
    mark("Ctrl+Space: the kernel's names and the model's suggestion, each under its own heading"),
    mark("Inline completion is disabled in the engine settings (editor_completion.enabled)"),
    mark("No installed model supports fill-in-the-middle: install a small one, e.g. ollama pull qwen2.5-coder:1.5b"),
    mark("Paused: the completion model would evict the model CarlEgid is using"),
    mark("Paused while the GPU is busy with an answer or a generation"),
)
# the browser kernel (notebook_browser.js, notebook_kernel.js with backend "browser", notebook_provenance.js)
IN_BROWSER = mark("Runs in this browser only when you click Run: Python compiled to WebAssembly, no network, nothing "
                  "runs on this computer, only the packages of CarlEgid's local copy. A computed value is not a "
                  "measurement.")
BROWSER_LABELS = (
    IN_BROWSER, mark("This computer"), mark("In the browser (Pyodide)"), mark("Where the cells run"),
    mark("Shut down the kernel first"),
    mark("A cell stops after {seconds} s · memory {memory} MB · Stop ends the browser kernel: its variables are lost"),
    mark("Ran [{n}] · {seconds} s · in the browser"), mark("Error [{n}] · {seconds} s · in the browser"),
    mark("Ran in the browser (Pyodide) [{n}], in an earlier session"),
    mark("Ran in the browser (Pyodide) {time} · {seconds} s · {status}"),
    mark("Kernel: Pyodide {pyodide} · Python {python} · in the browser: no network, nothing ran on this computer"),
    mark("Files: only in the browser's memory, nothing read or written on this computer"),
)
# provenance (notebook_provenance.js): the run records, where an output came from, what depends on what, redo this
PROVENANCE_LABELS = (
    mark("Where this came from"), mark("Run what depends on this"), mark("Redo this"), mark("Run them"), mark("Close"),
    mark("Stored in the file: no run on this machine recorded these outputs. CarlEgid has not run or checked them."),
    mark("No run of this cell is recorded on this machine yet"),
    mark("Ran on this machine {time} · {seconds} s · {status}"), mark("completed"), mark("error"),
    mark("interrupted: Stop or the time limit"), mark("the kernel stopped"),
    mark("The outputs in the file match this run"), mark("The outputs in the file differ from what this run produced"),
    mark("The code changed after this run"), mark("Same outputs as the run before of this code"),
    mark("Different outputs from the run before of this code"), mark("Depends on"),
    mark("Depends on a cell no longer in this notebook"),
    mark("Kernel: Python {python} · IPython {ipython} · ipykernel {ipykernel} · sandbox {sandbox} · network {network}"),
    mark("Environment {id}: Python {python}, {count} packages"), mark("Installed now: the same environment"),
    mark("Installed now: a different environment (Redo this names what differs)"),
    mark("The environment installed now differs from the one of the last recorded run"),
    mark("Files read"), mark("Files written"), mark("Not known: the cell failed before its files were noted"),
    mark("None seen (files opened by compiled code are not seen)"),
    mark("A record says what ran and with what. A computed value is not a measurement."),
    mark("Runs cell {n} and the cells that depend on it: {cells}"),
    mark("No other cell depends on cell {n}: only it would run"), mark("About {seconds} s, from their last runs"),
    mark("Time not known: some of them never ran here"), mark("Nothing runs until you click."),
    mark("Redo the run of cell {n}: cells {cells}, in the order they ran"),
    mark("A cell of this run is no longer in the notebook: it cannot be repeated"),
    mark("{count} earlier runs it depended on are no longer kept: the redo may be incomplete"),
    mark("Cell {n} changed since: its code as it is now would run"), mark("Environment then and now: the same"),
    mark("Environment then and now: what differs"), mark("and {count} more"), mark("the same"), mark("changed since"),
    mark("Missing"), mark("Not checked"),
    mark("Kernel: {language} {version} · {package} · sandbox {sandbox} · network {network}"),
    mark("Environment {id}: {language} {version}, {count} packages"),
    mark("Not noted: CarlEgid notes the files a cell opens in Python cells only"),
)
# its own packages (notebook_packages.js, runtime/kernel_env.py): declared, approved once, built once, never from a cell
PACKAGES_LABELS = (
    mark("Packages"), mark("Packages · {count}"), mark("Packages of this CodiCEBook"),
    mark("No packages declared: the cells run in CarlEgid's environment, read-only"),
    mark("Its own environment is built and ready"), mark("Not built yet"),
    mark("Building… the network reaches only the package registries"), mark("The build failed: {detail}"),
    mark("Add"), mark("Remove {name}"), mark("A package and its versions, e.g. numpy>=1.26"),
    mark("Not a package line: {line}. A name, extras and versions only"), mark("Cells ask to install: {names}"),
    mark("Declare them"), mark("Downloaded when it builds: {names}"), mark("Taken from CarlEgid's environment: {names}"),
    mark("Build the environment"), mark("Approved by {who} on {when}"), mark("Unsaved: the list is saved before it builds"),
    mark("Not valid, never built: {lines}"), mark("Build log"),
    mark("Packages are code written by others and run with these cells: declare only what you trust. CarlEgid's own "
         "environment is never changed, and a cell never installs anything: declare packages here instead."),
)
# whole cells (notebook.js, notebook_cells.js: copy, paste, merge, split, hide, line numbers, the keys) and find
# (notebook_find.js)
CELL_LABELS = (
    mark("More actions"), mark("{count} cells deleted"), mark("Code hidden: show it"), mark("Output hidden: show it"),
    mark("{count} cells cut"), mark("{count} cells pasted"), mark("{count} cells copied"), mark("{count} cells merged"),
    mark("Cell split"), mark("Keys"), mark("Close"), mark("Copy"), mark("Cut"), mark("Paste below"),
    mark("Merge with the cell below"), mark("Split at the cursor"), mark("Show the code"), mark("Hide the code"),
    mark("Show the output"), mark("Hide the output"), mark("Show line numbers"), mark("Hide line numbers"),
    mark("Find and replace"), mark("Undo"), mark("All keys (H)"),
    mark("Edit the cell"), mark("Leave the cell"), mark("Run the cell and go to the next"), mark("Next / previous cell"),
    mark("Select more cells"), mark("Add a cell above / below"), mark("Make it code / text"),
    mark("Copy / cut / paste cells (Shift+V: above)"), mark("Merge the selected cells"),
    mark("Split the cell at the cursor"), mark("Delete the cells"), mark("Undo the last change to cells"),
    mark("Hide or show the output / the code"), mark("Line numbers"), mark("Find and replace in every cell"),
    mark("This list"), mark("Save"),
    mark("Find"), mark("Replace with"), mark("Match case"), mark("Previous match"), mark("Next match"), mark("Replace"),
    mark("Replace all"), mark("{current} of {total}"), mark("No matches"), mark("Replaced {count}"),
)
# widgets (notebook_widgets.js, notebook_widget_controls.js): ipywidgets drawn here, a missing library named
WIDGET_LABELS = (
    mark("Saved state of this widget: run its cell to use it"),
    mark("The kernel stopped: run the cell again to use this control"),
    mark("CodiCEBook does not draw this control yet: {model}"),
    mark("This widget needs the JavaScript of {library} ({model}), which CodiCEBook does not include: it cannot be "
         "shown here"),
    mark("A widget's message was too large to reach this page"),
    mark("This HTML widget needs JavaScript that is not inside the output ({sources}): a CodiCEBook page loads nothing "
         "from the network, so it cannot be shown here"),
    mark("HTML widget"),
    # notebook_render.js: under an error of a desktop window that cannot open (tkinter, Qt, pygame: no display)
    mark("A notebook has no desktop window: use ipywidgets for buttons and controls, and matplotlib for charts "
         "(plt.show())."),
    mark("An HTML widget of this output, drawn in a closed frame: its scripts reach neither this page nor the network. "
         "A drawn value is not a measurement."),
)
ICON_NOTE = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
             'stroke-linejoin="round" aria-hidden="true"><path d="M12 9v4"/><path d="M12 17h.01"/>'
             '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>')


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
            "language": ipynb.language_key(notebook.data)}


def _fallback(notebook: ipynb.Notebook) -> str:
    """The cells as text, shown without a script."""
    cells = []
    for cell in notebook.data["cells"]:
        source = escape(ipynb.source_text(cell))
        cells.append(f'<pre class="nb-plain">{source}</pre>' if cell.get("cell_type") == "code"
                     else f'<div class="nb-plain-text">{source}</div>')
    return "<noscript>" + "\n".join(cells) + "</noscript>"


def ran_here(cell: dict) -> bool:
    """The cell's outputs come from a run of CarlEgid's kernels (notebook_kernel.js marks them: "machine", or "browser"
    for the browser kernel), not from the file."""
    mark = (cell.get("metadata") or {}).get("codicebook")
    return isinstance(mark, dict) and mark.get("kernel") in ("machine", "browser")


def stored_outputs(data: dict) -> tuple[bool, bool]:
    """(some code cell holds outputs that did not come from a run of CarlEgid's, the stored execution counts do not
    rise from top to bottom)."""
    code = [cell for cell in data["cells"] if cell.get("cell_type") == "code"]
    numbers = [cell.get("execution_count") for cell in code if isinstance(cell.get("execution_count"), int)]
    held = any(cell.get("outputs") and not ran_here(cell) for cell in code)
    return held, any(later < earlier for earlier, later in zip(numbers, numbers[1:]))


def _header(name: str, notebook: ipynb.Notebook) -> str:
    found = ipynb.kernel(notebook.data)
    languages = "".join(f'<button type="button" data-lang="{key}" aria-pressed="false">{label}</button>'
                        for key, label in LANGUAGES)
    return (f'<header class="nb-top"><div class="nb-row"><p class="nb-brand">CodiCEBook</p><h1>{escape(name)}</h1>'
            f'<p class="nb-kernel" role="status"><span class="nb-dot" aria-hidden="true"></span>'
            f'<span class="nb-kernel-name">{escape(found.display_name)}</span>'
            f'<span class="nb-state">· {span("Not running")}</span></p>'
            f'<div class="nb-lang" role="group" data-t-label="Language" aria-label="Language" hidden>{languages}</div>'
            f'<div class="nb-save" hidden><span class="nb-unsaved" aria-hidden="true"></span>'
            f'<span class="nb-status" aria-live="polite"></span>'
            f'<button type="button" class="primary" data-act="save">{span("Save")}</button></div></div>'
            f'<p class="nb-sub">{span(RUNS_NOTHING)}</p></header>')


def render_page(source: Source, title: str = "", standalone: bool = False) -> str:
    text = text_of(source, ENTRY)
    notebook = ipynb.parse(text)
    name = title.strip() or "CodiCEBook"
    held, disordered = stored_outputs(notebook.data)
    lines = ([f'<p>{span(STORED)}</p>'] if held else []) + ([f'<p>{span(OUT_OF_ORDER)}</p>'] if disordered else [])
    stored = (f'<div class="nb-stored" role="note">{ICON_NOTE}<div>{"".join(lines)}</div></div>'
              if held or (disordered and any(c.get("outputs") for c in notebook.data["cells"])) else "")
    editor = "" if standalone else f' data-editor="{escape(vendored.path_of(EDITOR))}"'
    body = (f'<div class="nb" data-language="{escape(ipynb.language_key(notebook.data))}"{editor}>{_header(name, notebook)}'
            f'{stored}<p class="nb-bar nb-readonly" hidden>{span(READ_ONLY)}</p>'
            f'<div class="nb-layout"><nav class="nb-contents" data-t-label="Contents" aria-label="Contents">'
            f'<h2>{span("Contents")}</h2><ol></ol></nav>'
            f'<main class="nb-cells" id="nb-cells">{_fallback(notebook)}</main></div>'
            f'<p class="nb-keys">{span(KEYS)}</p></div>'
            f'<script type="application/json" id="nb-data">'
            f'{json_island(json.dumps(payload(text, notebook), ensure_ascii=False, separators=(",", ":")))}</script>'
            + vendored.script_tags(*LIBRARIES))
    code = page_code()
    html = kind_code.attach(page(name, body, "" if standalone else vendored.katex_style()), code)
    if standalone:              # one file: the libraries inlined, the mathematics as MathML (no KaTeX fonts)
        html = kind_code.inline(vendored.inline(html, *LIBRARIES), code)
        html = html.replace("<html lang=", "<html data-standalone lang=", 1)
    return html


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every CodiCEBook page (kind_code.py): its scripts (the completion module first)
    with the labels in every language, and its style sheet; the same bytes for every notebook."""
    script = "\n".join([completion_script()] + [asset(name) for name in SCRIPTS])
    return kind_code.build("notebook", script, asset("notebook.css"),
                           LABELS + KERNEL_LABELS + SWITCH_LABELS + ACCESS_LABELS + ASSIST_LABELS + PROVENANCE_LABELS
                           + PACKAGES_LABELS + BROWSER_LABELS + WIDGET_LABELS + CELL_LABELS)


def completion_script() -> str:
    """lib/completion.js as it is (CommonJS) made the page's window.CarlEgidCompletion; "" when that folder is missing
    (the page then offers the kernel's names and the words only)."""
    try:
        text = COMPLETION.read_text(encoding="utf-8")
    except OSError:
        return ""
    return "(function () {\nvar module = { exports: {} };\n" + text + "\nwindow.CarlEgidCompletion = module.exports;\n})();"


def render(source: Source, title: str = "") -> Files:
    files = kept_sources(source)
    files.update(vendored.files(*LIBRARIES, EDITOR))
    files.update(vendored.katex_files())
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title).encode("utf-8")
    return files


UNTITLED_KEY = "codicebook_untitled"      # metadata of a new notebook: its first Save by hand asks for a name


def blank(title: str = "", language: str = "") -> dict[str, str]:
    """An empty Python notebook (the page offers Julia and R while it has no code), marked as not named yet: the
    page asks for its name at the first Save by hand (notebook_life.js), then drops the mark."""
    data = json.loads(ipynb.blank("python"))
    data["metadata"][UNTITLED_KEY] = True
    return {ENTRY: ipynb.dumps(data)}


_LINE_MAGIC = re.compile(r"^\s*(?:[\w.]+\s*=\s*)?(?:%{1,2}[A-Za-z]|!)|^\s*[\w.]+\?{1,2}\s*$")
_PYTHON_BODIES = {"time", "timeit", "capture", "prun", "debug"}     # cell magics whose body is still Python


def _commented(lines: list[str]) -> list[str]:
    return [line if line.lstrip().startswith("#") else "# " + line for line in lines]


def _code_for_script(body: str, language: str) -> str:
    """A code cell's text with what is not the language commented out, as Jupytext does: IPython magics ('%matplotlib',
    '!ls', 'files = !ls', 'len?'), a cell magic's line ('%%time') and, when its body is not Python ('%%bash'), the
    whole cell; in Julia a cell started in help, shell or package mode ('?', ';', ']')."""
    lines = body.split("\n")
    if language == "python":
        first = lines[0].strip() if lines else ""
        if first.startswith("%%"):
            name = first[2:].split(None, 1)[0] if first[2:].strip() else ""
            return "\n".join(_commented(lines) if name not in _PYTHON_BODIES else _commented(lines[:1]) + [
                "# " + line if _LINE_MAGIC.match(line) else line for line in lines[1:]])
        return "\n".join("# " + line if _LINE_MAGIC.match(line) else line for line in lines)
    if language == "julia" and body.lstrip()[:1] in ("?", ";", "]"):
        return "\n".join(_commented(lines))
    return body


def script_text(text: str) -> tuple[str, str]:
    """(the extension, the notebook as a script in the "percent" format editors and Jupytext read: '# %%' cells,
    Markdown as comments, magics commented out so the script runs)."""
    data = ipynb.parse(text).data
    language = ipynb.language_key(data)
    extension = SCRIPT_EXTENSIONS.get(language, "txt")
    parts = []
    for cell in data["cells"]:
        body = ipynb.source_text(cell).rstrip("\n")
        if cell.get("cell_type") == "code":
            parts.append("# %%\n" + _code_for_script(body, language))
        else:
            commented = "\n".join(("# " + line).rstrip() for line in body.splitlines())
            parts.append(f"# %% [{cell.get('cell_type')}]\n{commented}")
    return extension, "\n\n".join(parts) + "\n"


def _figures(data: dict) -> Iterator[tuple[dict, dict, str, str]]:
    """(the output, its assets, the media type, the asset's id) of every part of an output that runtime/kernel.py
    large_outputs moved to the asset store."""
    for cell in data["cells"]:
        for output in cell.get("outputs") or []:
            assets = ((output.get("metadata") or {}).get("codicebook") or {}).get("assets")
            for mime, part in list((assets if isinstance(assets, dict) else {}).items()):
                if isinstance(part, dict) and part.get("id"):
                    yield output, assets, mime, str(part["id"])


def output_assets(source: Source) -> tuple[str, ...]:
    """The ids of the assets the notebook's outputs show (rendering.export_assets)."""
    return tuple(dict.fromkeys(asset_id for _, _, _, asset_id in _figures(ipynb.parse(text_of(source, ENTRY)).data)))


def with_figures(source: Source) -> str:
    """The notebook with the parts of its outputs kept in the asset store (given as _assets/<id>) back inside it, as
    base64: an exported file holds them wherever it is opened. The text as it is when it has none; a part whose bytes
    are not given keeps its address."""
    text = text_of(source, ENTRY)
    if not any(path.startswith("_assets/") for path in source):
        return text
    notebook = ipynb.parse(text)
    for output, assets, mime, asset_id in _figures(notebook.data):
        found = source.get(f"_assets/{asset_id}")
        if not isinstance(found, bytes):
            continue
        output.setdefault("data", {})[mime] = base64.b64encode(found).decode("ascii")
        del assets[mime]
        if not assets:
            del output["metadata"]["codicebook"]
    return ipynb.dumps(notebook.data, notebook.layout)


def _ipynb(source: Source, title: str) -> ExportResult:
    return ExportResult(True, f"{slug(title or 'notebook')}.ipynb", "application/x-ipynb+json",
                        with_figures(source).encode("utf-8"))


def _script(source: Source, title: str) -> ExportResult:
    extension, text = script_text(text_of(source, ENTRY))
    return ExportResult(True, f"{slug(title or 'notebook')}.{extension}", "text/plain; charset=utf-8",
                        text.encode("utf-8"))


def _html(source: Source, title: str) -> ExportResult:
    return ExportResult(True, f"{slug(title or 'notebook')}.html", "text/html; charset=utf-8",
                        render_page({**source, ENTRY: with_figures(source)}, title, standalone=True).encode("utf-8"))


EXPORTS = {
    "html": Export("html", "text/html; charset=utf-8", _html),
    "ipynb": Export("ipynb", "application/x-ipynb+json", _ipynb),
    "script": Export("script", "text/plain; charset=utf-8", _script),
}

KIND = Kind("notebook", ENTRY, render, validate, EXPORTS,
            "a Jupyter notebook (CodiCEBook): code, Markdown and stored outputs in a plain notebook.ipynb, read, "
            "edited and commented in the page; its owner may run its Python cells on this machine (the kernel "
            "capability, off unless interface.notebook_kernel and his permission)", blank=blank,
            capabilities=CAPABILITIES)
