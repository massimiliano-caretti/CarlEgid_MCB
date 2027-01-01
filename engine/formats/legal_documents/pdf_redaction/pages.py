"""Page checks: covered text still extractable, dark annotations, tiny or hidden text."""

from __future__ import annotations


from engine.formats.legal_documents.pdf_content import (
    PageScan,
    area,
    bounds,
    center_inside,
    intersection,
    is_dark,
    is_white,
    luminance,
)

from engine.formats.legal_documents.pdf_redaction.report import (
    COVER_MIN_AREA,
    DARK_ANNOTATIONS,
    Finding,
    TINY_FONT,
    _box_text,
    _resolve,
    _snip,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.legal_documents.pdf_redaction.report import PdfReport


def _annotations(page) -> list:
    annotations = _resolve(page.get("/Annots"))
    if not annotations:
        return []
    out = []
    for annotation in annotations:
        try:
            out.append(_resolve(annotation))
        except Exception:                            # noqa: BLE001
            continue
    return out


def _annotation_boxes(annotation) -> list[tuple]:
    """QuadPoints boxes (Redact / Highlight) or the Rect."""
    boxes = []
    try:
        quads = _resolve(annotation.get("/QuadPoints"))
        if quads:
            values = [float(_resolve(v)) for v in quads]
            for i in range(0, len(values) - 7, 8):
                boxes.append(bounds([(values[j], values[j + 1]) for j in range(i, i + 8, 2)]))
        rect = _resolve(annotation.get("/Rect"))
        if not boxes and rect and len(rect) == 4:
            x0, y0, x1, y1 = (float(_resolve(v)) for v in rect)
            boxes.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    except (TypeError, ValueError):                  # a damaged annotation: no box (it is not an area)
        return boxes
    return boxes


def _annotation_color(annotation, key: str):
    color = _resolve(annotation.get(key))
    if not color:
        return None
    from engine.formats.legal_documents.pdf_content import _color_from

    return _color_from(list(color))


def _glyphs_in(scan: PageScan, box, predicate=None) -> list[tuple]:
    """(run, index) of the glyphs whose centre lies in the box."""
    found = []
    for run in scan.runs:
        if predicate is not None and not predicate(run):
            continue
        for index, glyph in enumerate(run.glyphs):
            if center_inside(glyph.box, box):
                found.append((run, index))
    return found


def _text_of(found: list[tuple]) -> str:
    return "".join(run.glyphs[index].text for run, index in found).strip()


def _dark_background(scan: PageScan, run, index) -> bool:
    glyph = run.glyphs[index]
    # black has luminance 0: "or 1" made it light, so white text on black was removed as hidden (review 2026-10-29)
    return any(fill.order < run.order and not is_white(fill.color) and luminance(fill.color) is not None
               and luminance(fill.color) < 0.6 and center_inside(glyph.box, fill.box) for fill in scan.fills)


def check_pages(report: PdfReport, scans: list[PageScan], pages) -> None:
    for scan, page in zip(scans, pages):
        report.truncated = report.truncated or scan.truncated
        page_box = scan.box
        # dark fills that cover glyphs drawn before them, or dark glyphs drawn on top of them
        for fill in scan.fills:
            if not is_dark(fill.color) or area(fill.box) < COVER_MIN_AREA or fill.hidden_layer:
                continue
            if area(page_box) and area(fill.box) >= 0.9 * area(page_box):
                continue                                         # a dark page background, not a box
            found = _glyphs_in(scan, fill.box, lambda run, f=fill: run.render_mode != 3 and (
                run.order < f.order or is_dark(run.color)))
            if found:
                report.covered.append(Finding(scan.number, "text under a dark filled box", _text_of(found), fill.box))
                report.areas.append((scan.number, fill.box, "dark box"))
        for annotation in _annotations(page):
            subtype = str(annotation.get("/Subtype", ""))
            boxes = _annotation_boxes(annotation)
            if subtype == "/Redact":
                for box in boxes:
                    text = _text_of(_glyphs_in(scan, box))
                    report.redact_annotations.append(Finding(scan.number, "Redact annotation not applied", text, box,
                                                             f"overlay {annotation.get('/OverlayText')!s}"
                                                             if annotation.get("/OverlayText") else ""))
                    report.areas.append((scan.number, box, "Redact annotation"))
                continue
            dark = is_dark(_annotation_color(annotation, "/IC")) or (
                subtype in ("/Highlight", "/Ink", "/FreeText") and is_dark(_annotation_color(annotation, "/C")))
            if subtype in DARK_ANNOTATIONS and dark or subtype == "/Stamp":
                for box in boxes:
                    found = _glyphs_in(scan, box, lambda run: run.render_mode != 3)
                    if found:
                        kind = f"text under a {subtype[1:]} annotation" + ("" if dark else " (it may cover it)")
                        report.covered.append(Finding(scan.number, kind, _text_of(found), box))
                        if dark:
                            report.areas.append((scan.number, box, f"{subtype[1:]} annotation"))
        # hidden text
        groups: dict[str, list] = {"hidden layer": [], "white text": [], "invisible text (render mode 3)": [],
                                   "text outside the page": [], "tiny text": []}
        for run in scan.runs:
            for index, glyph in enumerate(run.glyphs):
                if run.hidden_layer:
                    groups["hidden layer"].append((run, index))
                elif area(page_box) and intersection(glyph.box, page_box) == 0 and area(glyph.box) > 0:
                    groups["text outside the page"].append((run, index))
                elif run.render_mode == 3:
                    groups["invisible text (render mode 3)"].append((run, index))
                elif is_white(run.color) and run.render_mode in (0, 2, 4, 6) and not _dark_background(scan, run, index):
                    groups["white text"].append((run, index))
                elif 0 < run.font_size < TINY_FONT:
                    groups["tiny text"].append((run, index))
        for kind, found in groups.items():
            text = _text_of(found)
            if text.strip():
                detail = "normal for the OCR text layer of a scanned page" if kind.startswith("invisible") else ""
                report.hidden.append(Finding(scan.number, kind, text, None, detail))
        # images over text (scanned pages with OCR text put the text under the image: reported, not redacted)
        for image in scan.images:
            under = [(run, i) for run, i in _glyphs_in(scan, image.box) if run.order < image.order
                     and run.render_mode != 3]
            if under and area(image.box) < 0.9 * (area(page_box) or 1):
                report.image_notes.append(f"page {scan.number} {_box_text(image.box)}: an image drawn over text "
                                          f"{_snip(_text_of(under), 80)!r} (if the image is a black box, the text "
                                          "is still extractable)")
