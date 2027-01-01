"""
The code kind: one source file of any language (snippet.<ext>: snippet.py, snippet.rs, snippet.sql...) shown with line
numbers and highlighting (highlight.py: Pygments when installed, plain otherwise), copy-friendly. The line numbers are
CSS counters, so selecting and copying the code never takes them along, and a Copy button copies the file as written.
A click on a line's number links to it (#L10 in the address marks and shows that line, #L10-L14 a range).
The owner or an editor edits it in the page (kinds/edit_kit.py, assets/code_edit.js): CodeMirror 6, the bundle the
notebook kind ships (a file of the version, fetched only by the editor), the language that names the file, search,
line wrapping, undo / redo; Save publishes snippet.<extension>.

Run and Preview (every viewer, in the viewer's own browser, never on the engine; nothing runs before a press):
  Run        Python (the local Pyodide) and JavaScript: the page asks the runtime bridge (carlegid.run), and the
             interface runs the code in the Run panel's opaque runner (run/, artifact_page_run.js); the output comes
             back under the code. Without the bridge (an export, the page alone) or without the local Pyodide the
             button says so. Other programming languages get an honest note instead of a button.
  Preview    HTML (with its CSS / JS), SVG, Markdown, CSS (on a small sample) in a srcdoc iframe with
             sandbox="allow-scripts" (Markdown and CSS: no scripts at all), no same-origin, a CSP of default-src
             'none' plus inline script / style on top of the page's own (connect-src 'none', frame-src 'none'): it
             reaches neither the page nor the network. Beside the code on a wide screen, below it on a phone; the
             editor's preview follows the typing (debounced).
  Both are in _vendor/carlegid-code-run.<sha>.js (edit_kit.on_demand, with their labels), loaded at the first press; the
  html export carries that code inline.

  language_of(path)   the Pygments alias that the file name gives ("" when unknown); the extension decides, never a guess
  render              {"index.html": the page, the snippet kept}
  validate            exactly one snippet.<ext>, within the size limit
  runner_of(path)     "python" | "javascript" | "" (Run), previewer_of(path) "html" | "svg" | "markdown" | "css" | ""
  EXPORTS             source (the file as written, under its own extension), html (the page)
"""

from __future__ import annotations

import json
import re
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, highlight, kind_code, vendored
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.page_text import span
from engine.assistant.artifacts.kinds.theme import json_island
from engine.core.i18n import mark

ENTRY = "snippet.txt"
LABELS = (mark("Copy"), mark("Copied"), mark("Selected"), mark("Copy the code"))
RUN_LABEL, PREVIEW_LABEL, NO_PYTHON = mark("Run"), mark("Preview"), mark("Python is not installed here yet")
NOT_RUN = mark("Only Python and JavaScript run in the page")
TOOL_LABELS = (RUN_LABEL, NO_PYTHON, PREVIEW_LABEL, NOT_RUN)       # the head's tools (_tools): one of them per page
# the labels of assets/code_run.js, carried by its on-demand file (the reader's page does not)
RUN_LABELS = (
    mark("Output"), mark("Stop"), mark("Close the output"), mark("Hide the preview"), mark("Starting…"),
    mark("Loading Python…"), mark("Loading packages…"), mark("Running…"), mark("Finished in {seconds} s"),
    mark("Stopped"), mark("Error after {seconds} s"), NO_PYTHON, mark("Stopped: over the time limit ({seconds} s)"),
    mark("Stopped: over {mb} MB of memory"), mark("Figure {number}"), mark("The runner did not start"),
    mark("Python runs offline from a local copy of Pyodide, which is not on this computer yet."),
    mark("Run works when this AppliCE is opened in CarlEgid"), PREVIEW_LABEL, mark("In a sandbox, without network"),
    mark("Page preview"), mark("No output"), mark("The Markdown preview is not available in this copy"),
)
RUN_SCRIPTS = ("code_run.js",)
RUNNERS = {"py": "python", "js": "javascript", "mjs": "javascript", "cjs": "javascript"}
PREVIEWS = {"html": "html", "htm": "html", "svg": "svg", "md": "markdown", "markdown": "markdown", "css": "css"}
# programs that do not run in the page: an honest note instead of a Run button (data, markup and text get none)
PROGRAMS = frozenset({"ts", "tsx", "jsx", "rs", "go", "c", "h", "cpp", "hpp", "java", "kt", "rb", "php", "sh", "bash",
                      "sql", "swift", "cs", "lua", "r", "jl", "hs", "pl", "scala", "dart", "zig", "nim", "ex", "erl"})
MARKDOWN = "marked"                  # the Markdown preview's renderer (vendored.py), a file of the version
STEM = "snippet."
_SPAN = re.compile(r'(<span class="[^"]*">)(.*?)(</span>)', re.S)
_BASIC = {"py": "python", "js": "javascript", "mjs": "javascript", "ts": "typescript", "tsx": "tsx", "jsx": "jsx",
          "rs": "rust", "go": "go", "c": "c", "h": "c", "cpp": "cpp", "hpp": "cpp", "java": "java", "kt": "kotlin",
          "rb": "ruby", "php": "php", "sh": "bash", "bash": "bash", "sql": "sql", "html": "html", "css": "css",
          "json": "json", "yaml": "yaml", "yml": "yaml", "toml": "toml", "md": "markdown", "swift": "swift",
          "cs": "csharp", "lua": "lua", "r": "r", "jl": "julia", "hs": "haskell", "tex": "latex", "xml": "xml"}
EDITOR = "codemirror"                # the editor's bundle (vendored.py), a file of the version
# the editor's labels (assets/code_edit.js)
EDIT_LABELS = (mark("Language"), mark("File name"), mark("Search"), mark("Wrap lines"), mark("Code"), RUN_LABEL)
EDIT_SCRIPTS = ("code_edit.js",)
EDIT_STYLES = ("code_edit.css",)

CODE_CSS = """main.code { max-width: 72rem; margin: 0 auto; padding: 1.5rem 16px 3rem; }
.code-head { display: flex; align-items: center; justify-content: space-between; gap: 1rem; margin-bottom: .6rem; }
.code-head .name { font-family: ui-monospace, Menlo, Consolas, monospace; color: var(--ink-2); }
pre.lines { counter-reset: line; padding: .9em 0; tab-size: 4; }
pre.lines code { display: block; padding-right: 1em; }
pre.lines .line::before { counter-increment: line; content: counter(line); display: inline-block; width: 3.2em;
  margin-right: 1em; padding-right: .6em; text-align: right; color: color-mix(in srgb, var(--muted) 80%, var(--ink));
  border-right: 1px solid var(--border);
  user-select: none; -webkit-user-select: none; cursor: pointer; }
pre.lines .line.hl { display: inline-block; min-width: 100%; background: var(--mark); }
.code-head .tools { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem; }
.code-head .note { font-size: .85em; }
.code-head [data-action=run] { color: #fff; background: var(--accent-fill, var(--accent)); border-color: transparent; }
.code-head button[aria-disabled=true] { opacity: .6; cursor: not-allowed; }
@media print { .code-head button { display: none; } pre.lines { white-space: pre-wrap; } }
"""


def snippets(source: Source) -> list[str]:
    return sorted(path for path in source if path.startswith(STEM) and "/" not in path and len(path) > len(STEM))


def entry_of(source: Source) -> str | None:
    found = snippets(source)
    return found[0] if found else None


def _extension(path: str) -> str:
    return path.rsplit(".", 1)[-1].lower() if "." in path else ""


def runner_of(path: str) -> str:
    """How the snippet runs in the browser: "python" | "javascript" | "" (no Run)."""
    return RUNNERS.get(_extension(path), "")


def previewer_of(path: str) -> str:
    """How the snippet is previewed: "html" | "svg" | "markdown" | "css" | "" (no Preview)."""
    return PREVIEWS.get(_extension(path), "")


def language_of(path: str) -> str:
    """The Pygments alias of a file name, from its extension ("" when no lexer is known for it)."""
    extension = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    if highlight.available():
        from pygments.lexers import get_lexer_for_filename
        from pygments.util import ClassNotFound
        try:
            aliases = get_lexer_for_filename(path).aliases
            return aliases[0] if aliases else _BASIC.get(extension, "")
        except ClassNotFound:
            return ""
    return _BASIC.get(extension, "")


def split_lines(html: str) -> list[str]:
    """Highlighted HTML (flat spans, as highlight.py makes it) cut into lines: a span across lines closes and opens again."""
    def per_line(match: re.Match) -> str:
        opener, inner, closer = match.groups()
        return opener + inner.replace("\n", f"{closer}\n{opener}") + closer
    lines = _SPAN.sub(per_line, html).split("\n")
    return lines[:-1] if len(lines) > 1 and lines[-1] == "" else lines


def validate(source: Source) -> list[str]:
    found = snippets(source)
    if not found:
        return [f"a code artifact needs one {STEM}<extension> file (snippet.py, snippet.rs, ...)"] + size_problems(source)
    problems = [f"give one snippet file, not {', '.join(found)} (remove the others: content null)"] if len(found) > 1 \
        else []
    return problems + size_problems(source)


def _tools(path: str) -> tuple[str, tuple[str, ...]]:
    """The head's Run / Preview buttons (or the note) for this snippet, and the labels they need in the page."""
    runner, previewer, extension = runner_of(path), previewer_of(path), _extension(path)
    if runner:
        return (f'<button type="button" data-action="run" data-runner="{runner}" data-t-label="{RUN_LABEL}" '
                f'aria-label="{RUN_LABEL}">'
                f'▶ {span(RUN_LABEL)}</button>', (RUN_LABEL,) + ((NO_PYTHON,) if runner == "python" else ()))
    if previewer:
        return (f'<button type="button" data-action="preview" data-previewer="{previewer}" aria-pressed="false" '
                f'data-t-label="{PREVIEW_LABEL}" aria-label="{PREVIEW_LABEL}">◧ {span(PREVIEW_LABEL)}</button>', (PREVIEW_LABEL,))
    if extension in PROGRAMS:
        return f'<span class="note muted">{span(NOT_RUN)}</span>', (NOT_RUN,)
    return "", ()


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every code page (kind_code.py): its scripts with every label a page may show, its
    style sheet, and the editor and the Run / Preview code it loads later; the same bytes for every snippet."""
    script = asset("applice_kit.js") + "\n" + asset("code.js") + "\n" + asset(edit_kit.BOOT)
    return kind_code.build("code", script, CODE_CSS, LABELS + TOOL_LABELS, common=False, parts=(
        edit_kit.code("code", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS),
        edit_kit.on_demand("code", "run", RUN_SCRIPTS, RUN_LABELS)))


def render_page(source: Source, title: str = "", marker: str = "", run_code: str = "", markdown: str = "",
                editor: str = "") -> str:
    """The page; `marker` is the editor's (edit_kit.editor), left out of the exports; `run_code` the file Run and
    Preview load at the first press (edit_kit.on_demand), `markdown` the Markdown renderer's and `editor` CodeMirror's:
    without them (the html export: one self-contained file) that code is in the page."""
    path = entry_of(source) or ENTRY
    code = text_of(source, path)
    lines = split_lines(highlight.highlight(code, language_of(path)))
    body = "".join(f'<span class="line">{line}\n</span>' for line in lines)     # the newline is copied, the number not
    tools, labels = _tools(path)
    head = (f'<div class="code-head"><span class="name">{escape(path)}</span><span class="tools">{tools}'
            '<button type="button" data-action="copy" data-t-title="Copy the code" data-t-label="Copy the code" '
            f'title="Copy the code" aria-label="Copy the code">{span("Copy")}</button></span></div>')
    island = json_island(json.dumps({"path": path, "code": code}, ensure_ascii=False))
    script, loads = "", ""
    if run_code:
        loads = f' data-run="{escape(run_code)}"' + (f' data-md="{escape(markdown)}"' if markdown else "")
    elif tools and NOT_RUN not in labels:            # the export: Run and Preview's code inline (Markdown's too)
        _, inline = edit_kit.on_demand("code", "run", RUN_SCRIPTS, RUN_LABELS)
        script = inline.decode("utf-8")
        if previewer_of(path) == "markdown":
            script += "\n" + vendored.data(MARKDOWN).decode("utf-8")
    loads += f' data-editor="{escape(editor)}"' if editor else ""
    return kind_code.page(page_code(), title.strip() or path, f'{marker}<main class="code"{loads}>\n{head}\n'
                          f'<div class="code-body"><pre class="lines"><code>{body}</code></pre></div>\n</main>',
                          island, script=script, standalone=not marker)


def render(source: Source, title: str = "") -> Files:
    files = {path: data for path, data in kept_sources(source).items() if not vendored.is_vendored(path)}
    path = entry_of(source) or ENTRY
    marker, built = edit_kit.editor("code", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS,
                                    {"path": path, "code": text_of(source, path), "editor": vendored.path_of(EDITOR)})
    files.update(built)
    files.update(vendored.files(EDITOR, MARKDOWN))
    files.update(kind_code.files(page_code()))
    run_path, _ = edit_kit.on_demand("code", "run", RUN_SCRIPTS, RUN_LABELS)
    files["index.html"] = render_page(source, title, marker, run_path, vendored.path_of(MARKDOWN),
                                      vendored.path_of(EDITOR)).encode("utf-8")
    return files


def _source(source: Source, title: str) -> ExportResult:
    path = entry_of(source) or ENTRY
    extension = path.rsplit(".", 1)[-1]
    return ExportResult(True, f"{slug(title or 'snippet')}.{extension}", "text/plain; charset=utf-8",
                        text_of(source, path).encode("utf-8"))


EXPORTS = {
    "source": Export("source", "text/plain; charset=utf-8", _source),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
}

KIND = Kind("code", ENTRY, render, validate, EXPORTS,
            "One source file of any language (snippet.<ext>) with line numbers and highlighting")
