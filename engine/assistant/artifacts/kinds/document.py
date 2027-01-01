"""
The document kind: index.md (Markdown) rendered as a styled, printable page (light / dark, phone width), with an
editor in the page (assets/doc_editor.js: "Edit" -> rich text over contenteditable, saved back as Markdown through
assets/md_convert.js and the runtime bridge as a new version; doc_find.js find and replace, doc_insert.js the table
menu, contents, footnotes, page breaks, highlight and the download menu, whose Word and PDF the engine makes through
the bridge's carlegid.export, doc_paste.js rich paste and image upload). What only an editor or a download needs is
_build/document-format.<sha>.js (edit_kit.on_demand): the sanitizer (doc_markup.js), the HTML -> Markdown converter
(md_convert.js) and the colour menus and alignment tools (doc_format.js / .css, with their labels). The editor loads
it at the first "Edit", and Save and the .md download wait for it (never written without it): a reader's page does
not carry them.
Text colour, highlight colour and a paragraph's or heading's alignment are a closed HTML subset in the Markdown
(doc_markup.py, the same sanitizer as assets/doc_markup.js): <span style="color: #..; background-color: #.."> and
<div align="center|right|justify"> around the blocks; anything else is stripped or stays text. The source is kept in
that canonical form (render), the .md export too; Word, PDF and the web page get real colours and alignment, and the
page shows every colour readable in both themes (a preset's dark variant, any other colour adjusted).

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
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import doc_markup, edit_kit, kind_code, office
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.lenient import strip_fences
from engine.assistant.artifacts.kinds.markdown import render_markdown
from engine.assistant.artifacts.kinds.office_icons import button, icon
from engine.assistant.artifacts.kinds.pdf import PDF_MEDIA_TYPE, html_to_pdf, missing_pdf_tool, pdf_printer
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import localized, mark, msg

ENTRY = "index.md"
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg")
EDITOR_SCRIPTS = ("office.js", "asset_address.js", "doc_editor.js", "doc_find.js", "doc_insert.js", "doc_paste.js")
# loaded on demand (format_tools): the sanitizer first, then Save's converter, then the colour and alignment tools
FORMAT_SCRIPTS = ("doc_markup.js", "md_convert.js", "doc_format.js")
BLOCKS = (("p", mark("Paragraph")), ("h1", mark("Heading 1")), ("h2", mark("Heading 2")), ("h3", mark("Heading 3")),
          ("h4", mark("Heading 4")), ("h5", mark("Heading 5")), ("h6", mark("Heading 6")))
# the presets of the colour menus (doc_markup.PRESETS), with their names as the page shows them
COLOURS = (("grey", mark("Grey")), ("red", mark("Red")), ("orange", mark("Orange")), ("yellow", mark("Yellow")),
           ("green", mark("Green")), ("teal", mark("Teal")), ("blue", mark("Blue")), ("purple", mark("Purple")),
           ("pink", mark("Pink")))
# an image the viewer adds is kept in the AppliCE's files (carlegid.files.add); without them, in the document itself
CAPABILITIES = {"files": True}
LABELS = (
    mark("Edit"), mark("Done"), mark("Bold"), mark("Italic"), mark("Underline"), mark("Strikethrough"),
    mark("Inline code"), mark("Bulleted list"), mark("Numbered list"), mark("Checklist"), mark("Quote"),
    mark("Code block"), mark("Link"), mark("Table"), mark("Image"), mark("Text style"), mark("{count} words"),
    mark("Edited in the document"), mark("Address"), mark("Text"), mark("Insert link"), mark("Cancel"),
    mark("Column {number}"), mark("This document has no images yet: give the path of one of its files."),
    mark("Image file"), mark("Description"), mark("Insert image"), *(label for _, label in BLOCKS),
    # find and replace (doc_find.js)
    mark("Find"), mark("Replace with"), mark("Find and replace"), mark("Match case"), mark("Whole words only"),
    mark("Previous match"), mark("Next match"), mark("Close"), mark("Replace"), mark("Replace all"),
    mark("{current} of {total}"), mark("No matches"), mark("Replaced {count}"),
    # the table menu, the insert menu, highlight, download (doc_insert.js)
    mark("Insert row above"), mark("Insert row below"), mark("Insert column left"), mark("Insert column right"),
    mark("Align column left"), mark("Align column center"), mark("Align column right"), mark("Delete row"),
    mark("Delete column"), mark("Delete table"), mark("Table options"), mark("Insert"), mark("Horizontal line"),
    mark("Page break"), mark("Table of contents"), mark("Table of contents: add headings to fill it"),
    mark("Footnote"), mark("Footnote text"), mark("Insert footnote"), mark("Apply"), mark("Highlight"),
    mark("Download"), mark("Markdown (.md)"), mark("Web page (.html)"), mark("Print or save as PDF"), mark("Contents"),
    # the engine's exports through the bridge (carlegid.export)
    mark("Word document (.docx)"), mark("PDF document (.pdf)"), mark("Preparing the file…"), mark("Downloaded {name}"),
    # rich paste and images (doc_paste.js)
    mark("Image"), mark("Not an image"), mark("The image is too large (at most {size} MB)"), mark("Adding the image…"),
    mark("Upload from computer"), mark("Remove image"),
    # the toolbar's text colour, highlight colour and alignment buttons (their tools: FORMAT_LABELS)
    mark("Text colour"), mark("Highlight colour"), mark("Align left"), mark("Align center"), mark("Align right"),
    mark("Justify"),
    # Save or the .md download when the on-demand file could not be loaded (doc_editor.js)
    mark("The editing tools did not load: try again"),
)
# the colour menus (assets/doc_format.js): in its own file, loaded at the first Edit
FORMAT_LABELS = (mark("Automatic"), mark("No colour"), mark("Custom colour"), *(label for _, label in COLOURS))

DOCUMENT_CSS = """main.document { max-width: 46rem; margin: 0 auto; padding: 2.5rem 1.25rem 4rem; }
main.document h1:first-child { margin-top: 0; }
main.document li > p { margin: .2em 0; }
main.document input[type=checkbox] { margin-right: .4em; }
main.document ul:not(.checklist) > li:has(> input[type=checkbox]:first-child,
  > p:first-child > input[type=checkbox]:first-child) { list-style: none; margin-left: calc(1.2em - 40px); }
main.document nav.toc { border: 1px solid var(--border); border-radius: 10px; padding: .6em 1.2em; margin: 1.2em 0; }
main.document nav.toc ol { margin: 0; padding-left: 1.2em; }
main.document nav.toc .toc-3 { margin-left: 1.2em; } main.document nav.toc .toc-4 { margin-left: 2.4em; }
main.document .page-break { border-top: 2px dashed var(--border); margin: 2em 0; height: 0; }
main.document sup.fn-ref a { text-decoration: none; padding: 0 .1em; }
main.document section.footnotes { font-size: .9em; color: var(--ink-2); margin-top: 3em; }
main.document section.footnotes a.fn-back { text-decoration: none; }
@media (max-width: 600px) { main.document { padding: 1.25rem 16px 3rem; } }
@media print {
  :root { --bg: #fff; --surface: #fff; --ink: #000; --ink-2: #333; --code-bg: #f4f4f4; --border: #ccc; }
  body { font-size: 11pt; } main.document { max-width: none; padding: 0; }
  pre, table, blockquote, img, .math-block { break-inside: avoid; }
  h1, h2, h3, h4 { break-after: avoid; }
  .page-break { break-before: page; border: 0 !important; height: 0; margin: 0; }
  .page-break::after { display: none; }
  pre { white-space: pre-wrap; }
  a[href^="http"]::after { content: " (" attr(href) ")"; font-size: .85em; color: var(--ink-2); }
}
@page { margin: 18mm 16mm; }
""" + doc_markup.CSS


def document_title(markdown: str, title: str = "") -> str:
    if title.strip():
        return title.strip()
    _, headings = render_markdown(markdown, rich=True)
    return next((text for level, _, text in headings if level == 1), "") or "Document"


def _toolbar() -> str:
    options = "".join(f'<option value="{value}" data-t="{escape(label)}">{escape(label)}</option>'
                      for value, label in BLOCKS)
    groups = (
        button("undo", "Undo", "undo") + button("redo", "Redo", "redo"),
        '<select data-act="block" data-t-title="Text style" data-t-keys="Ctrl+Alt+0…6" title="Text style (Ctrl+Alt+0…6)"'
        f' aria-keyshortcuts="Control+Alt+0 Control+Alt+1 Control+Alt+2 Control+Alt+3">{options}</select>',
        "".join(button("", label, name, keys=keys, extra=f' data-cmd="{command}"', pressed=False)
                for command, label, name, keys in (
            ("bold", "Bold", "bold", "Ctrl+B"), ("italic", "Italic", "italic", "Ctrl+I"),
            ("underline", "Underline", "underline", "Ctrl+U"),
            ("strikeThrough", "Strikethrough", "strike", "Alt+Shift+5"))) + button("highlight", "Highlight", "highlight")
        + button("code", "Inline code", "code"),
        button("text-colour", "Text colour", "text-color", extra=' aria-haspopup="dialog" disabled')
        + button("fill-colour", "Highlight colour", "fill", extra=' aria-haspopup="dialog" disabled'),
        "".join(button(f"align-{how}", label, f"align-{how}", pressed=how == "left",
                       keys=f"Ctrl+Shift+{key}, Alt+Shift+{key}",            # Google Docs' and one Chrome leaves
                       extra=f' data-align="{how}" aria-keyshortcuts="Control+Shift+{key} Alt+Shift+{key}" disabled')
                for how, label, key in (("left", "Align left", "L"), ("center", "Align center", "E"),
                                        ("right", "Align right", "R"), ("justify", "Justify", "J"))),
        button("", "Bulleted list", "list", keys="Ctrl+Shift+8", extra=' data-cmd="insertUnorderedList"', pressed=False)
        + button("", "Numbered list", "list-ordered", keys="Ctrl+Shift+7", extra=' data-cmd="insertOrderedList"',
                 pressed=False)
        + button("checklist", "Checklist", "checklist", keys="Ctrl+Shift+9"),
        button("quote", "Quote", "quote") + button("codeblock", "Code block", "code-block"),
        button("link", "Link", "link", keys="Ctrl+K") + button("table", "Table", "table") + button("image", "Image", "image")
        + button("insert", "Insert", "plus") + button("find", "Find and replace", "search"),
    )
    tools = "".join(f'<span class="group">{group}</span>' for group in groups)
    return ('<div class="office-bar doc-bar" role="toolbar" aria-label="Document" '
            f'data-format="{escape(format_tools()[0])}">'
            f'<span class="doc-tools" hidden>{tools}</span><span class="spacer"></span>'
            '<span class="word-count" aria-live="polite"></span><span class="office-status" aria-live="polite"></span>'
            '<span class="office-dot"></span><span class="doc-view">'
            + button("download", "Download", "download")
            + f'<button type="button" data-act="edit">{icon("edit")}<span data-t="Edit">Edit</span></button>'
            '<button type="button" data-act="done" hidden><span data-t="Done">Done</span></button>'
            + button("save", "Save", primary=True) + "</span></div>")


def format_tools() -> tuple[str, bytes]:
    """(path, bytes) of the sanitizer, the HTML -> Markdown converter and the colour and alignment tools, loaded by
    the editor at the first Edit or before the first Save / .md download."""
    return edit_kit.on_demand("document", "format", FORMAT_SCRIPTS, FORMAT_LABELS, ("doc_format.css",))


def render_page(markdown: str, title: str = "", editor: bool = False, images: tuple[str, ...] = (),
                shared: bool = False) -> str:
    """The page; with the editor (the artifact's own page) a toolbar, its scripts and the list of the images among
    the artifact's files; without it (the html / pdf / office exports) the document alone. `shared`: the editor's
    code as the kind's shared files (page_code(), kind_code.py), else inline."""
    body, headings = render_markdown(markdown, rich=True)
    name = title.strip() or next((text for level, _, text in headings if level == 1), "") or "Document"
    main = f'<main class="document">\n{body}\n</main>'
    if not editor:
        return page(name, main, DOCUMENT_CSS)
    data = json_island(json.dumps({"images": list(images)}, ensure_ascii=False))
    return kind_code.page(page_code(), name, _toolbar() + main, data, standalone=not shared)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every document's own page (kind_code.py): the editor's scripts and labels, the
    style sheet, and the format tools it loads on the first Edit; the same bytes for every document."""
    return kind_code.build("document", "\n".join(asset(script) for script in EDITOR_SCRIPTS),
                           DOCUMENT_CSS + asset("office.css") + asset("doc_editor.css"), LABELS,
                           parts=(format_tools(),))


def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    markdown = text_of(source, ENTRY)
    unfenced = doc_markup.clean(strip_fences(markdown))     # a whole document wrapped in ```markdown by a model;
    if unfenced != markdown:                                # colours and alignment in their canonical form only
        files[ENTRY] = unfenced.encode("utf-8")
    images = tuple(sorted(path for path in source if path.lower().endswith(IMAGE_SUFFIXES)))
    files["index.html"] = render_page(unfenced, title, editor=True, images=images, shared=True).encode("utf-8")
    files.update(kind_code.files(page_code()))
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
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: doc_markup.clean(text_of(source, ENTRY)).encode()),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(text_of(source, ENTRY), title).encode("utf-8")),
    "pdf": Export("pdf", PDF_MEDIA_TYPE, _pdf, _missing_pdf),
    **{target: Export(target, office.MEDIA_TYPES[target], _office(target), office.missing_office)
       for target in ("docx", "odt", "rtf")},
}

KIND = Kind("document", ENTRY, render, validate, EXPORTS,
            "Markdown with headings, tables, code and math as a styled page, edited in the page; pdf, docx, odt, rtf",
            blank=blank, capabilities=CAPABILITIES)
