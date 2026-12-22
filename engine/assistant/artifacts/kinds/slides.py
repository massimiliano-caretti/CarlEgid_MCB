"""
The slides kind: a deck from an outline, as one self-contained page: an editor in the page (a thumbnail strip to
reorder, add, duplicate and delete slides, click-to-edit text with a small toolbar, seven layouts, images, speaker
notes, five themes and an accent colour; Save writes slides.md or slides.json back as a new version), the
presentation (keys, 1-9, F, N, P, swipe) and a presenter view (current, next, notes, timer) in a second window or
split in the page; print CSS gives one slide per landscape page.

  Outline     slides.md or slides.json, read by slides_model.py (layouts, regions, directives, themes)
  render      {"index.html": the deck with its editor, the outline kept (a fenced slides.md unwrapped), and the charts
              and shapes tools (_build/slides-edit.<sha>.js, edit_kit.py: loaded for the owner or an editor only)}
  objects     a slide's charts (column, bar, line, pie, donut; data in a ```chart block; column and bar stacked or
              stacked to 100%, axis titles) and shapes (rectangle, rounded, ellipse, line, arrow; <!-- shape: ... -->,
              a box shape turned by rot): slides_objects.py reads them, slides_draw.py draws them as SVG in the
              theme's colours, slides_pptx_objects.py makes native PowerPoint charts, shapes and connectors
  EXPORTS     html (the deck with the presentation, no editor), the outline as md or json, pdf (printed through
              pdf.py; LibreOffice from the .pptx when no browser is there), pptx (slides_pptx.py: layouts, notes,
              theme colours, images; python-pptx only when installed), odp (that .pptx through LibreOffice), png
              (a .zip with one picture per slide, slides_png.py: a headless Chrome / Chromium)
  system      slides.json may import a design system ("system": "<artifact id>"): its accent colour and fonts
              (design_tokens.py; the snapshot _system/tokens.json the core writes)
  blank(title)  {"slides.md": a title slide and one content slide}
"""

from __future__ import annotations

import base64
import json
import re

from engine.assistant.artifacts.kinds import design_tokens, edit_kit, kind_code, office
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.pdf import PDF_MEDIA_TYPE, html_to_pdf, missing_pdf_tool, pdf_printer
from engine.assistant.artifacts.kinds.slides_model import (JSON_ENTRY, MARKDOWN_ENTRY, MAX_SLIDES, Deck, Outline,
                                                           deck_json, deck_markdown, json_problems, outline, read)
from engine.assistant.artifacts.kinds.slides_page import (OBJECT_LABELS, OBJECT_SCRIPTS, OBJECT_STYLES, page_code,
                                                         render_page)
from engine.core.i18n import localized, msg

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg")
# Image uploads on for every deck (the owner, 2026-11-16): the editor's pictures go to the artifact's asset store
CAPABILITIES = {"files": True}
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
               "webp": "image/webp", "avif": "image/avif", "svg": "image/svg+xml"}
_ASSET_ID = re.compile(r"/_assets/([A-Za-z0-9_-]{1,64})$")
Slide = Outline          # the plain outline's slide (kept for the importers and the tests)

__all__ = ["KIND", "Slide", "deck_title", "outline", "render_deck", "themed"]


def deck_title(source: Source, title: str = "") -> str:
    own, slides = outline(source)
    return title.strip() or own or next((slide.title for slide in slides if slide.title), "") or "Slides"


def themed(source: Source) -> tuple[Deck, str]:
    """The deck and the extra style of an imported design system (its accent when the deck has none, its fonts)."""
    deck = read(source)
    tokens = design_tokens.imported(source, "slides")
    style = ""
    if tokens:
        colours, fonts = tokens.get("colors", {}), tokens.get("fonts", {})
        accent = colours.get("accent") or colours.get("primary")
        if accent and not deck.accent and re.match(r"^#[0-9a-fA-F]{6}$", accent):
            deck.accent = accent
        for var, names in (("--sl-head", ("heading", "display", "title")), ("--sl-body", ("body", "text"))):
            font = next((fonts[name] for name in names if name in fonts), "")
            if font:
                style += f"{var}: {font};"
    return deck, style


def _images(source: Source) -> tuple[str, ...]:
    return tuple(sorted(path for path in source if path.lower().endswith(IMAGE_SUFFIXES)
                        and not path.startswith("_")))


def render_deck(source: Source, title: str = "", editor: bool = True) -> str:
    deck, style = themed(source)
    return render_page(deck, deck_title(source, title), _images(source), editor=editor, extra_style=style)


def _data_uri(source: Source, src: str) -> str:
    """An image of the version (or an asset the export was given as _assets/<id>) as a data: address."""
    found = _ASSET_ID.search(src)
    path = f"_assets/{found.group(1)}" if found else src
    data = source.get(path)
    if not isinstance(data, bytes):
        return src
    suffix = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    kind = IMAGE_TYPES.get(suffix) or ("image/png" if data.startswith(b"\x89PNG") else "image/jpeg")
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"


def export_page(source: Source, title: str) -> str:
    """The deck without the editor, its images carried in the page (a downloaded file, a print)."""
    deck, style = themed(source)
    for slide in deck.slides:
        if slide.image and not slide.image.startswith("data:"):
            slide.image = _data_uri(source, slide.image)
    return render_page(deck, deck_title(source, title), (), editor=False, extra_style=style)


def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    if MARKDOWN_ENTRY in source and JSON_ENTRY not in source:
        unfenced = lenient.strip_fences(text_of(source, MARKDOWN_ENTRY))
        if unfenced != text_of(source, MARKDOWN_ENTRY):
            files[MARKDOWN_ENTRY] = unfenced.encode("utf-8")
            source = {**source, MARKDOWN_ENTRY: unfenced}
    marker, built = edit_kit.editor("slides", OBJECT_SCRIPTS, OBJECT_STYLES, OBJECT_LABELS, {}, core=False)
    deck, style = themed(source)
    files["index.html"] = render_page(deck, deck_title(source, title), _images(source), extra_style=style,
                                      marker=marker).encode("utf-8")
    files.update(built)
    files.update(kind_code.files(page_code()))
    return files


def validate(source: Source) -> list[str]:
    if JSON_ENTRY not in source and MARKDOWN_ENTRY not in source:
        return [f"a deck needs {MARKDOWN_ENTRY} or {JSON_ENTRY} (its outline)"]
    problems = size_problems(source)
    broken = json_problems(source)
    if broken:
        return problems + broken
    count = len(read(source).slides) if JSON_ENTRY in source else len(outline(source)[1])
    if count == 0:
        problems.append("the outline has no slide")
    if count > MAX_SLIDES:
        problems.append(f"{count} slides: at most {MAX_SLIDES}")
    return problems


def _outline_markdown(source: Source, title: str) -> bytes:
    if MARKDOWN_ENTRY in source and JSON_ENTRY not in source:
        return text_of(source, MARKDOWN_ENTRY).encode("utf-8")
    return deck_markdown(read(source)).encode("utf-8")


def _outline_json(source: Source, title: str) -> bytes:
    if JSON_ENTRY in source:
        return text_of(source, JSON_ENTRY).encode("utf-8")
    made = deck_json(read(source))
    made["title"] = deck_title(source, title)
    return json.dumps(made, ensure_ascii=False, indent=2).encode("utf-8")


def _pdf(source: Source, title: str) -> ExportResult:
    name = f"{slug(deck_title(source, title))}.pdf"
    if pdf_printer() is None and office.missing_office() is None:
        made = _pptx(source, title)
        if made.ok:
            return office.export(made.content, ".pptx", ("pdf",), name)
    return html_to_pdf(export_page(source, title), name)


def _missing_pdf() -> str | None:
    return None if office.missing_office() is None and _missing_pptx() is None else missing_pdf_tool()


def _pptx(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.slides_pptx import build_pptx
    deck, _ = themed(source)
    return build_pptx(deck_title(source, title), deck, source)


def _odp(source: Source, title: str) -> ExportResult:
    made = _pptx(source, title)
    if not made.ok:
        return made
    return office.export(made.content, ".pptx", ("odp",), f"{slug(deck_title(source, title))}.odp")


def _png(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.slides_png import slides_zip
    return slides_zip(export_page(source, title), len(read(source).slides) or 1, deck_title(source, title))


def _missing_png() -> str | None:
    from engine.assistant.artifacts.kinds.slides_png import missing_browser
    return missing_browser()


def _missing_pptx() -> str | None:
    from engine.assistant.artifacts.kinds.slides_pptx import missing_pptx
    return missing_pptx()


def _missing_odp() -> str | None:
    return _missing_pptx() or office.missing_office()


def blank(title: str = "", language: str = "") -> dict[str, str]:
    name, subtitle, point, idea, other = (localized(text, language) for text in (
        msg("Untitled"), msg("Subtitle"), msg("First point"), msg("An idea"), msg("Another idea")))
    return {MARKDOWN_ENTRY: f"# {title.strip() or name}\n\n{subtitle}\n\n---\n\n# {point}\n\n- {idea}\n- {other}\n"}


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: export_page(source, title).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8", _outline_markdown),
    "json": text_export("json", "application/json", _outline_json),
    "pdf": Export("pdf", PDF_MEDIA_TYPE, _pdf, _missing_pdf),
    "pptx": Export("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", _pptx,
                   _missing_pptx),
    "odp": Export("odp", office.MEDIA_TYPES["odp"], _odp, _missing_odp),
    "png": Export("png", "application/zip", _png, _missing_png),
}

KIND = Kind("slides", MARKDOWN_ENTRY, render, validate, EXPORTS,
            "a deck from a Markdown or JSON outline, edited in the page (layouts, themes, notes), presented with a "
            "presenter view; pdf, pptx, odp and png exports", blank=blank, capabilities=CAPABILITIES)
