"""
The mermaid kind: diagram.mmd (Mermaid text: flowchart, sequence, class, state, ER, gantt, pie...) drawn in the page
by the vendored Mermaid (vendored.py, securityLevel strict), light / dark, with an SVG download button.

  render      {"index.html": the page, "diagram.mmd" kept, "_vendor/mermaid.min.js"}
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
from pathlib import Path

from engine.assistant.artifacts.kinds import vendored
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.theme import json_island, page

ENTRY = "diagram.mmd"
SVG_TIMEOUT_S = 60
NO_SVG_TOOL = ("SVG export of a Mermaid diagram needs Google Chrome or Chromium (to run Mermaid) and none is installed. "
               "Open the page and use its SVG button, or install one of them (CarlEgid never installs it by itself).")

MERMAID_CSS = """main.diagram { max-width: 100%; padding: 2rem 16px 3rem; display: flex; flex-direction: column;
  align-items: center; gap: 1rem; }
#diagram { width: 100%; display: flex; justify-content: center; overflow-x: auto; }
#diagram svg { max-width: 100%; height: auto; }
.diagram-tools { position: fixed; top: 10px; right: 12px; }
.carlegid-error { margin: 0; padding: .9em 1em; border-radius: 8px; border: 1px solid var(--s8); max-width: 46rem;
  width: 100%; background: var(--surface); font: 13px/1.45 ui-monospace, Menlo, Consolas, monospace;
  white-space: pre-wrap; }
.carlegid-error[hidden] { display: none; }
.carlegid-error strong { color: var(--s8); }
@media print { .diagram-tools { display: none; } main.diagram { padding: 0; } }
"""
_SVG_OUT = re.compile(r'id="carlegid-svg-out"[^>]*data-svg="([A-Za-z0-9+/=]+)"|data-svg="([A-Za-z0-9+/=]+)"[^>]*'
                      r'id="carlegid-svg-out"')


def validate(source: Source) -> list[str]:
    if ENTRY not in source:
        return [f"a mermaid artifact needs {ENTRY} (the diagram's Mermaid text)"] + size_problems(source)
    problems = [] if text_of(source, ENTRY).strip() else [f"{ENTRY} is empty"]
    return problems + size_problems(source)


def render_page(source: Source, title: str = "", for_export: bool = False) -> str:
    island = json_island(json.dumps({"code": text_of(source, ENTRY), "export": for_export}, ensure_ascii=False))
    body = ('<main class="diagram">\n<div class="diagram-tools"><button type="button" data-action="svg" '
            'title="Download the diagram as SVG">SVG</button></div>\n'
            '<div id="diagram" role="img" aria-label="Diagram"></div>\n'
            '<pre id="carlegid-error" class="carlegid-error" role="alert" hidden></pre>\n</main>\n'
            + vendored.script_tags("mermaid"))
    return page(title.strip() or "Diagram", body, MERMAID_CSS, asset("mermaid.js"), island)


def render(source: Source, title: str = "") -> Files:
    files = {path: data for path, data in kept_sources(source).items() if not vendored.is_vendored(path)}
    files.update(vendored.files("mermaid"))
    files["index.html"] = render_page(source, title).encode("utf-8")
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
