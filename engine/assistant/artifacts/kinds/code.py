"""
The code kind: one source file of any language (snippet.<ext>: snippet.py, snippet.rs, snippet.sql...) shown with line
numbers and highlighting (highlight.py: Pygments when installed, plain otherwise), copy-friendly. The line numbers are
CSS counters, so selecting and copying the code never takes them along, and a Copy button copies the file as written.
A click on a line's number links to it (#L10 in the address marks and shows that line, #L10-L14 a range).
The owner or an editor edits it in the page (kinds/edit_kit.py, assets/code_edit.js): CodeMirror 6, the bundle the
notebook kind ships (a file of the version, fetched only by the editor), the language that names the file, search,
line wrapping, undo / redo; Save publishes snippet.<extension>.

  language_of(path)   the Pygments alias that the file name gives ("" when unknown); the extension decides, never a guess
  render              {"index.html": the page, the snippet kept}
  validate            exactly one snippet.<ext>, within the size limit
  EXPORTS             source (the file as written, under its own extension), html (the page)
"""

from __future__ import annotations

import json
import re
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, highlight, vendored
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.page_text import island as texts_island
from engine.assistant.artifacts.kinds.page_text import span
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import mark

ENTRY = "snippet.txt"
LABELS = (mark("Copy"), mark("Copied"), mark("Selected"), mark("Copy the code"))
STEM = "snippet."
_SPAN = re.compile(r'(<span class="[^"]*">)(.*?)(</span>)', re.S)
_BASIC = {"py": "python", "js": "javascript", "mjs": "javascript", "ts": "typescript", "tsx": "tsx", "jsx": "jsx",
          "rs": "rust", "go": "go", "c": "c", "h": "c", "cpp": "cpp", "hpp": "cpp", "java": "java", "kt": "kotlin",
          "rb": "ruby", "php": "php", "sh": "bash", "bash": "bash", "sql": "sql", "html": "html", "css": "css",
          "json": "json", "yaml": "yaml", "yml": "yaml", "toml": "toml", "md": "markdown", "swift": "swift",
          "cs": "csharp", "lua": "lua", "r": "r", "jl": "julia", "hs": "haskell", "tex": "latex", "xml": "xml"}
EDITOR = "codemirror"                # the editor's bundle (vendored.py), a file of the version
# the editor's labels (assets/code_edit.js)
EDIT_LABELS = (mark("Language"), mark("File name"), mark("Search"), mark("Wrap lines"), mark("Code"))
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
@media print { .code-head button { display: none; } pre.lines { white-space: pre-wrap; } }
"""


def snippets(source: Source) -> list[str]:
    return sorted(path for path in source if path.startswith(STEM) and "/" not in path and len(path) > len(STEM))


def entry_of(source: Source) -> str | None:
    found = snippets(source)
    return found[0] if found else None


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


def render_page(source: Source, title: str = "", marker: str = "") -> str:
    """The page; `marker` is the editor's (edit_kit.editor), left out of the exports."""
    path = entry_of(source) or ENTRY
    code = text_of(source, path)
    lines = split_lines(highlight.highlight(code, language_of(path)))
    body = "".join(f'<span class="line">{line}\n</span>' for line in lines)     # the newline is copied, the number not
    head = (f'<div class="code-head"><span class="name">{escape(path)}</span>'
            '<button type="button" data-action="copy" data-t-title="Copy the code" data-t-label="Copy the code" '
            f'title="Copy the code" aria-label="Copy the code">{span("Copy")}</button></div>')
    island = json_island(json.dumps({"path": path, "code": code}, ensure_ascii=False))
    script = asset("applice_kit.js") + "\n" + asset("code.js") + ("\n" + asset(edit_kit.BOOT) if marker else "")
    return page(title.strip() or path, f'{marker}<main class="code">\n{head}\n<pre class="lines"><code>{body}</code>'
                '</pre>\n</main>' + texts_island(LABELS, common=False), CODE_CSS, script, island)


def render(source: Source, title: str = "") -> Files:
    files = {path: data for path, data in kept_sources(source).items() if not vendored.is_vendored(path)}
    path = entry_of(source) or ENTRY
    marker, built = edit_kit.editor("code", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS,
                                    {"path": path, "code": text_of(source, path), "editor": vendored.path_of(EDITOR)})
    files.update(built)
    files.update(vendored.files(EDITOR))
    files["index.html"] = render_page(source, title, marker).encode("utf-8")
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
