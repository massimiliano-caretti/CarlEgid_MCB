"""
The mermaid kind: diagram.mmd (Mermaid text: flowchart, sequence, class, state, ER, gantt, pie...) drawn in the page
by the vendored Mermaid (vendored.py, securityLevel strict), light / dark, with zoom (buttons, Ctrl+wheel, + - 0),
pan (drag, the wheel) and fit (the first view readable: assets/readable_view.js), and SVG / PNG downloads of the
portable drawing (light colours, labels as SVG text: the same drawing as the svg export, which Inkscape and office
programs draw as it is).

  editor      for the owner or an editor only (kinds/edit_kit.py, assets/mermaid_edit.js): "Edit source", the text in
              CodeMirror beside the drawing, drawn again as it is typed (debounced), an error in plain words with the
              last good drawing kept; Save publishes diagram.mmd. A reader's page carries only the boot (edit_boot.js)
  render      {"index.html": the page, "diagram.mmd" kept, "_vendor/mermaid.min.js", the editor's files: _build/
              mermaid-edit.<sha>.js and mermaid-data.<sha>.js, _vendor/codemirror-*.js (fetched only by the editor)}
  validate    diagram.mmd present and not empty, within the size limit (the syntax is Mermaid's: errors are shown in
              the page)
  EXPORTS     mmd (the text), html (one standalone page, Mermaid inlined, ~2.6 MB), svg (drawn by a headless Chrome /
              Chromium when one is installed, else the reason and the page's own SVG button)
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import tempfile
from functools import cache
from pathlib import Path

from engine.assistant.artifacts.kinds import edit_kit, kind_code, vendored
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.office_icons import icon
from engine.assistant.artifacts.kinds.page_text import NO_DOWNLOAD
from engine.assistant.artifacts.kinds.theme import json_island
from engine.core.i18n import mark

ENTRY = "diagram.mmd"
SVG_TIMEOUT_S = 60
NO_SVG_TOOL = ("SVG export of a Mermaid diagram needs Google Chrome or Chromium (to run Mermaid) and none is installed. "
               "Open the page and use its SVG button, or install one of them (CarlEgid never installs it by itself).")

LABELS = (mark("Zoom in"), mark("Zoom out"), mark("Zoom to fit"), mark("Download the diagram as SVG"),
          mark("Download the diagram as PNG"), NO_DOWNLOAD)
EDITOR = "codemirror"                # the source editor's bundle (vendored.py), a file of the version
EDIT_LABELS = (mark("Edit source"), mark("Diagram source"), mark("Drawn"), mark("Search"),
               mark("The first line should name the kind of diagram, for example flowchart TD, sequenceDiagram or pie"),
               mark("Line {line}: a bracket opened here is not closed"), mark("Line {line} stops before it is complete"),
               mark("Line {line}: “{word}” is not expected here"), mark("Line {line}: Mermaid cannot read this"),
               mark("The drawing shown is the last one that worked"), mark("Mermaid's own message"))
EDIT_SCRIPTS = ("mermaid_edit.js",)
EDIT_STYLES = ("code_edit.css", "mermaid_edit.css")
MERMAID_CSS = """main.diagram { max-width: 100%; padding: 3.2rem 16px 2rem; display: flex; flex-direction: column;
  align-items: center; gap: 1rem; }
#diagram { position: relative; width: 100%; height: calc(100vh - 6rem); min-height: 12rem; overflow: hidden;
  touch-action: none; cursor: grab; }
#diagram.dragging { cursor: grabbing; }
.diagram-canvas { position: absolute; left: 0; top: 0; transform-origin: 0 0; }
.diagram-canvas svg { display: block; width: 100%; height: 100%; max-width: none !important; }
.diagram-tools { position: fixed; top: 10px; right: 12px; display: flex; gap: 4px; align-items: center; z-index: 2; }
.diagram-tools button { display: inline-flex; align-items: center; justify-content: center; min-width: 2.2rem;
  padding: .3rem .55rem; }
.diagram-tools .zoom-level { min-width: 3.2em; text-align: center; font-size: 12px; color: var(--ink-2); }
.diagram-note { position: fixed; top: 52px; right: 12px; margin: 0; max-width: 24rem; padding: .6em .8em;
  border-radius: 8px; border: 1px solid var(--border); background: var(--surface); font-size: 13px; z-index: 2; }
.diagram-note[hidden] { display: none; }
.carlegid-error { margin: 0; padding: .9em 1em; border-radius: 8px; border: 1px solid var(--s8); max-width: 46rem;
  width: 100%; background: var(--surface); font: 13px/1.45 ui-monospace, Menlo, Consolas, monospace;
  white-space: pre-wrap; }
.carlegid-error[hidden] { display: none; }
.carlegid-error strong { color: var(--s8); }
@media print { .diagram-tools, .diagram-note { display: none; } main.diagram { padding: 0; }
  #diagram { height: auto; overflow: visible; }
  .diagram-canvas { position: static; transform: none !important; width: auto !important; height: auto !important; }
  .diagram-canvas svg { max-width: 100% !important; height: auto; } }
"""
_SVG_OUT = re.compile(r'id="carlegid-svg-out"[^>]*data-svg="([A-Za-z0-9+/=]+)"|data-svg="([A-Za-z0-9+/=]+)"[^>]*'
                      r'id="carlegid-svg-out"')


def validate(source: Source) -> list[str]:
    if ENTRY not in source:
        return [f"a mermaid artifact needs {ENTRY} (the diagram's Mermaid text)"] + size_problems(source)
    problems = [] if text_of(source, ENTRY).strip() else [f"{ENTRY} is empty"]
    return problems + size_problems(source)


def render_page(source: Source, title: str = "", for_export: bool = False, marker: str = "") -> str:
    """The page; `for_export` the drawing for an svg / png export; `marker` the source editor's (edit_kit.editor),
    left out of the exports. A page with the editor's marker links the kind's shared files (page_code(),
    kind_code.py); an export carries them inline."""
    data = json_island(json.dumps({"code": text_of(source, ENTRY), "export": for_export}, ensure_ascii=False))
    def tool(action: str, label: str, inner: str) -> str:
        return (f'<button type="button" data-action="{action}" data-t-title="{label}" data-t-label="{label}" '
                f'title="{label}" aria-label="{label}">{inner}</button>')
    tools = (tool("zoom-out", "Zoom out", icon("minus")) + '<span class="zoom-level" aria-live="polite">100%</span>'
             + tool("zoom-in", "Zoom in", icon("plus")) + tool("fit", "Zoom to fit", icon("fit"))
             + tool("svg", "Download the diagram as SVG", "SVG") + tool("png", "Download the diagram as PNG", "PNG"))
    body = (f'{marker}<main class="diagram">\n<div class="diagram-tools" role="toolbar" aria-label="Diagram">{tools}</div>\n'
            f'<p class="diagram-note" role="status" hidden data-t="{NO_DOWNLOAD}">{NO_DOWNLOAD}</p>\n'
            '<div id="diagram" role="img" aria-label="Diagram"></div>\n'
            '<pre id="carlegid-error" class="carlegid-error" role="alert" hidden></pre>\n</main>\n'
            + vendored.script_tags("mermaid"))
    return kind_code.page(page_code(), title.strip() or "Diagram", body, data, standalone=not marker)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every diagram page (kind_code.py): its scripts and labels and its style sheet
    (Mermaid itself is the vendored library); the same bytes for every diagram."""
    script = asset("applice_kit.js") + "\n" + asset("readable_view.js") + "\n" + asset("mermaid.js")
    script += "\n" + asset(edit_kit.BOOT)
    return kind_code.build("mermaid", script, MERMAID_CSS, LABELS, common=False,
                           parts=(edit_kit.code("mermaid", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS),))


def render(source: Source, title: str = "") -> Files:
    files = {path: data for path, data in kept_sources(source).items() if not vendored.is_vendored(path)}
    files.update(vendored.files("mermaid", EDITOR))
    marker, built = edit_kit.editor("mermaid", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS,
                                    {"code": text_of(source, ENTRY), "editor": vendored.path_of(EDITOR)})
    files.update(built)
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, marker=marker).encode("utf-8")
    return files


def _find_browser() -> str | None:
    from engine.tools.web.headless_browser import find_browser     # lazy: the web tools are a heavy import
    return find_browser()


def missing_svg_tool() -> str | None:
    return None if _find_browser() else NO_SVG_TOOL


def svg_from_dom(dom: str) -> str | None:
    """The SVG the export page left in #carlegid-svg-out (base64), or None when the drawing failed."""
    match = _SVG_OUT.search(dom)
    if not match:
        return None
    return base64.b64decode(match.group(1) or match.group(2)).decode("utf-8", errors="replace")


def _svg(source: Source, title: str, runner=subprocess.run) -> ExportResult:
    browser = _find_browser()
    if not browser:
        return ExportResult(False, message=NO_SVG_TOOL)
    with tempfile.TemporaryDirectory(prefix="carlegid-artifact-mermaid-") as folder:
        root = Path(folder)
        (root / "_vendor").mkdir()
        for path, data in vendored.files("mermaid").items():
            (root / path).write_bytes(data)
        page_file = root / "index.html"
        page_file.write_text(render_page(source, title, for_export=True), encoding="utf-8")
        command = [browser, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                   f"--user-data-dir={root / 'profile'}", "--proxy-server=127.0.0.1:9",
                   "--proxy-bypass-list=<-loopback>", "--virtual-time-budget=10000", "--dump-dom", page_file.as_uri()]
        try:
            done = runner(command, capture_output=True, text=True, timeout=SVG_TIMEOUT_S, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            return ExportResult(False, message=f"SVG export through the headless browser failed: {error}")
    svg = svg_from_dom(done.stdout or "")
    if not svg:
        return ExportResult(False, message="Mermaid could not draw the diagram (open the page to see the error)")
    return ExportResult(True, f"{slug(title or 'diagram')}.svg", "image/svg+xml", svg.encode("utf-8"))


EXPORTS = {
    "mmd": text_export("mmd", "text/vnd.mermaid; charset=utf-8",
                       lambda source, title: text_of(source, ENTRY).encode("utf-8")),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: vendored.inline(render_page(source, title), "mermaid").encode("utf-8")),
    "svg": Export("svg", "image/svg+xml", lambda source, title: _svg(source, title), missing_svg_tool),
}

KIND = Kind("mermaid", ENTRY, render, validate, EXPORTS,
            "A Mermaid diagram (diagram.mmd: flowchart, sequence, class, gantt...) drawn offline, light / dark")
