"""
The document kind: index.md (Markdown) rendered as a styled, printable page (light / dark, phone width), with an
editor in the page (assets/doc_editor.js: "Edit" -> rich text over contenteditable, saved back as Markdown through
assets/md_convert.js and the runtime bridge as a new version).

  render(source, title="")   {"index.html": page, "index.md": the Markdown as given, other files kept}
  validate(source)           index.md present, within the size limit
  EXPORTS                    md (the source), html (the page, without the editor), pdf (pdf.py: headless Chrome or
                             wkhtmltopdf; LibreOffice when neither is there), docx / odt / rtf (LibreOffice through
                             office.py: the page -> .odt -> .docx / .rtf)
  blank(title)               {"index.md": "# <title>"}
"""

from __future__ import annotations

import json
import re
from html import escape

from engine.assistant.artifacts.kinds import office
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.lenient import strip_fences
from engine.assistant.artifacts.kinds.markdown import render_markdown
from engine.assistant.artifacts.kinds.office_icons import button, icon
from engine.assistant.artifacts.kinds.page_text import island
from engine.assistant.artifacts.kinds.pdf import PDF_MEDIA_TYPE, html_to_pdf, missing_pdf_tool, pdf_printer
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import localized, mark, msg

ENTRY = "index.md"
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg")
EDITOR_SCRIPTS = ("office.js", "md_convert.js", "doc_editor.js")
BLOCKS = (("p", mark("Paragraph")), ("h1", mark("Heading 1")), ("h2", mark("Heading 2")), ("h3", mark("Heading 3")))
LABELS = (
    mark("Edit"), mark("Done"), mark("Bold"), mark("Italic"), mark("Underline"), mark("Strikethrough"),
    mark("Inline code"), mark("Bulleted list"), mark("Numbered list"), mark("Checklist"), mark("Quote"),
    mark("Code block"), mark("Link"), mark("Table"), mark("Image"), mark("Text style"), mark("{count} words"),
    mark("Edited in the document"), mark("Address"), mark("Text"), mark("Insert link"), mark("Cancel"),
    mark("Column {number}"), mark("This document has no images yet: give the path of one of its files."),
    mark("Image file"), mark("Description"), mark("Insert image"), mark("To do"), *(label for _, label in BLOCKS),
)

DOCUMENT_CSS = """main.document { max-width: 46rem; margin: 0 auto; padding: 2.5rem 1.25rem 4rem; }
main.document h1:first-child { margin-top: 0; }
main.document li > p { margin: .2em 0; }
main.document input[type=checkbox] { margin-right: .4em; }
@media (max-width: 600px) { main.document { padding: 1.25rem 16px 3rem; } }
@media print {
  :root { --bg: #fff; --surface: #fff; --ink: #000; --ink-2: #333; --code-bg: #f4f4f4; --border: #ccc; }
  body { font-size: 11pt; } main.document { max-width: none; padding: 0; }
  pre, table, blockquote, img, .math-block { break-inside: avoid; }
  h1, h2, h3, h4 { break-after: avoid; }
  pre { white-space: pre-wrap; }
  a[href^="http"]::after { content: " (" attr(href) ")"; font-size: .85em; color: var(--ink-2); }
}
@page { margin: 18mm 16mm; }
"""


def document_title(markdown: str, title: str = "") -> str:
    if title.strip():
        return title.strip()
    _, headings = render_markdown(markdown)
    return next((text for level, _, text in headings if level == 1), "") or "Document"


def _toolbar() -> str:
    options = "".join(f'<option value="{value}" data-t="{escape(label)}">{escape(label)}</option>'
                      for value, label in BLOCKS)
    groups = (
        button("undo", "Undo", "undo") + button("redo", "Redo", "redo"),
        f'<select data-act="block" data-t-title="Text style" title="Text style">{options}</select>',
        "".join(button("", label, name, extra=f' data-cmd="{command}"', pressed=False) for command, label, name in (
            ("bold", "Bold", "bold"), ("italic", "Italic", "italic"), ("underline", "Underline", "underline"),
            ("strikeThrough", "Strikethrough", "strike"))) + button("code", "Inline code", "code"),
        button("", "Bulleted list", "list", extra=' data-cmd="insertUnorderedList"', pressed=False)
        + button("", "Numbered list", "list-ordered", extra=' data-cmd="insertOrderedList"', pressed=False)
        + button("checklist", "Checklist", "checklist"),
        button("quote", "Quote", "quote") + button("codeblock", "Code block", "code-block"),
        button("link", "Link", "link") + button("table", "Table", "table") + button("image", "Image", "image"),
    )
    tools = "".join(f'<span class="group">{group}</span>' for group in groups)
    return ('<div class="office-bar doc-bar" role="toolbar" aria-label="Document">'
            f'<span class="doc-tools" hidden>{tools}</span><span class="spacer"></span>'
            '<span class="word-count" aria-live="polite"></span><span class="office-status" aria-live="polite"></span>'
            '<span class="office-dot"></span><span class="doc-view">'
            f'<button type="button" data-act="edit">{icon("edit")}<span data-t="Edit">Edit</span></button>'
            '<button type="button" data-act="done" hidden><span data-t="Done">Done</span></button>'
            + button("save", "Save", primary=True) + "</span></div>")


def render_page(markdown: str, title: str = "", editor: bool = False, images: tuple[str, ...] = ()) -> str:
    """The page; with the editor (the artifact's own page) a toolbar, its scripts and the list of the images among
    the artifact's files; without it (the html / pdf / office exports) the document alone."""
    body, headings = render_markdown(markdown)
    name = title.strip() or next((text for level, _, text in headings if level == 1), "") or "Document"
    main = f'<main class="document">\n{body}\n</main>'
    if not editor:
        return page(name, main, DOCUMENT_CSS)
    data = json_island(json.dumps({"images": list(images)}, ensure_ascii=False))
    return page(name, _toolbar() + main + island(LABELS),
                DOCUMENT_CSS + asset("office.css") + asset("doc_editor.css"),
                "\n".join(asset(script) for script in EDITOR_SCRIPTS), data)


def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    markdown = text_of(source, ENTRY)
    unfenced = strip_fences(markdown)            # a whole document wrapped in ```markdown by a model
    if unfenced != markdown:
        files[ENTRY] = unfenced.encode("utf-8")
    images = tuple(sorted(path for path in source if path.lower().endswith(IMAGE_SUFFIXES)))
    files["index.html"] = render_page(unfenced, title, editor=True, images=images).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    problems = [] if ENTRY in source else [f"a document needs {ENTRY} (its Markdown)"]
    return problems + size_problems(source)


def _pdf(source: Source, title: str) -> ExportResult:
    markdown = text_of(source, ENTRY)
    name = f"{slug(document_title(markdown, title))}.pdf"
    if pdf_printer() is None and office.missing_office() is None:
        return office.export(office_html(markdown, title).encode("utf-8"), ".html", ("pdf",), name)
    return html_to_pdf(render_page(markdown, title), name)


def _missing_pdf() -> str | None:
    return None if office.missing_office() is None else missing_pdf_tool()


_CHECKBOX = re.compile(r'<input type="checkbox" disabled( checked)?>')


def office_html(markdown: str, title: str = "") -> str:
    """The page as the office files get it: a checklist's boxes as ☑ / ☐ (Writer would import a form control and
    lose whether it is ticked)."""
    return _CHECKBOX.sub(lambda found: "☑" if found.group(1) else "☐", render_page(markdown, title))


def _office(target: str):
    """The page converted by LibreOffice: .html -> .odt (Writer), then -> .docx / .rtf."""
    steps = ("odt",) if target == "odt" else ("odt", target)

    def run(source: Source, title: str) -> ExportResult:
        markdown = text_of(source, ENTRY)
        return office.export(office_html(markdown, title).encode("utf-8"), ".html", steps,
                             f"{slug(document_title(markdown, title))}.{target}")
    return run


def blank(title: str = "", language: str = "") -> dict[str, str]:
    name = title.strip() or localized(msg("Untitled"), language)
    return {ENTRY: f"# {name}\n\n"}


EXPORTS = {
    "md": text_export("md", "text/markdown; charset=utf-8", lambda source, title: text_of(source, ENTRY).encode()),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(text_of(source, ENTRY), title).encode("utf-8")),
    "pdf": Export("pdf", PDF_MEDIA_TYPE, _pdf, _missing_pdf),
    **{target: Export(target, office.MEDIA_TYPES[target], _office(target), office.missing_office)
       for target in ("docx", "odt", "rtf")},
}

KIND = Kind("document", ENTRY, render, validate, EXPORTS,
            "Markdown with headings, tables, code and math as a styled page, edited in the page; pdf, docx, odt, rtf",
            blank=blank)
