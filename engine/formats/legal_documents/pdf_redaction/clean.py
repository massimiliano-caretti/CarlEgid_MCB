"""The cleaned copy: text under boxes removed, metadata and scripts stripped, then verified."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.legal_documents.pdf_content import (
    PageScan,
    area,
    bounds,
    intersection,
    is_white,
    rewrite_unit,
    scan_document,
)

from engine.formats.legal_documents.pdf_redaction.report import (
    PdfCheckError,
    PdfReport,
    TINY_FONT,
    _resolve,
    _snip,
    open_reader,
)
from engine.formats.legal_documents.pdf_redaction.pages import (
    _annotation_boxes,
    _dark_background,
    _glyphs_in,
    check_pages,
)
from engine.formats.legal_documents.pdf_redaction.document import _action_kinds, _name_tree, check_document
from engine.formats.legal_documents.pdf_redaction.scrub import (clear_widget, drop_unused_images, residues,
                                                                scrub_marked_content, scrub_strings)


# --------------------------------------------------------------------------- #
# The cleaned copy
# --------------------------------------------------------------------------- #

@dataclass
class CleanOutcome:
    output: Path | None = None
    removed_glyphs: int = 0
    redacted_text: list[str] = field(default_factory=list)
    areas: int = 0
    images_removed: int = 0
    stripped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    verified: bool = False


def _matches_in_page(scan: PageScan, terms: list[str]) -> list[list[tuple]]:
    """Each occurrence of the terms (case-insensitive, also across runs) as its (run, glyph index) list."""
    flat = [(run, index) for run in scan.runs for index in range(len(run.glyphs))]
    pieces = [run.glyphs[index].text for run, index in flat]
    owner: list[int] = []
    for position, piece in enumerate(pieces):
        owner += [position] * len(piece)
    lowered = "".join(pieces).lower()
    occurrences = []
    for term in terms:
        term = term.lower()
        if not term:
            continue
        start = 0
        while (index := lowered.find(term, start)) >= 0:
            positions = sorted({owner[i] for i in range(index, index + len(term)) if i < len(owner)})
            occurrences.append([flat[p] for p in positions])
            start = index + len(term)
    return occurrences


def _strip_document(writer, outcome: CleanOutcome, strip_metadata: bool, remove_attachments: bool,
                    remove_javascript: bool) -> None:
    from pypdf.generic import NameObject

    root = writer._root_object
    if strip_metadata:
        writer.metadata = None
        removed = 0
        for key in ("/Metadata", "/PieceInfo"):
            if key in root:
                del root[NameObject(key)]
                removed += 1
        for page in writer.pages:
            for key in ("/Metadata", "/PieceInfo"):
                if key in page:
                    del page[NameObject(key)]
                    removed += 1
        outcome.stripped.append("metadata (Info, XMP, PieceInfo)")
    names = _resolve(root.get("/Names"))
    if remove_attachments:
        count = 0
        if names is not None and "/EmbeddedFiles" in names:
            count += len(_name_tree(names.get("/EmbeddedFiles")))
            del names[NameObject("/EmbeddedFiles")]
        if "/AF" in root:
            del root[NameObject("/AF")]
        for page in writer.pages:
            annotations = page.get("/Annots")
            if annotations is None:
                continue
            kept = [a for a in _resolve(annotations) if str(_resolve(a).get("/Subtype", "")) != "/FileAttachment"]
            count += len(_resolve(annotations)) - len(kept)
            from pypdf.generic import ArrayObject

            page[NameObject("/Annots")] = ArrayObject(kept)
        outcome.stripped.append(f"embedded files ({count})")
    if remove_javascript:
        count = 0
        if names is not None and "/JavaScript" in names:
            count += len(_name_tree(names.get("/JavaScript")))
            del names[NameObject("/JavaScript")]
        dangerous = {"/JavaScript", "/Launch", "/SubmitForm", "/ImportData"}
        open_action = root.get("/OpenAction")
        if open_action is not None and hasattr(_resolve(open_action), "get") and set(_action_kinds(open_action)) & dangerous:
            del root[NameObject("/OpenAction")]
            count += 1
        holders = [root] + list(writer.pages)
        for page in writer.pages:
            holders += [_resolve(a) for a in _resolve(page.get("/Annots")) or []]
        form = _resolve(root.get("/AcroForm"))
        if form is not None:
            stack = list(_resolve(form.get("/Fields")) or [])
            while stack and len(holders) < 20000:
                item = _resolve(stack.pop())
                if hasattr(item, "get"):
                    holders.append(item)
                    stack += list(_resolve(item.get("/Kids")) or [])
        for holder in holders:
            if not hasattr(holder, "get"):
                continue
            if "/AA" in holder:
                del holder[NameObject("/AA")]
                count += 1
            action = holder.get("/A")
            if action is not None and set(_action_kinds(action)) & dangerous:
                del holder[NameObject("/A")]
                count += 1
        outcome.stripped.append(f"JavaScript and launch / submit actions ({count})")


def clean_pdf(path: Path, output: Path, boxes: list[dict] | None = None, terms: list[str] | None = None,
              apply_redact_annotations: bool = True, cover_detected: bool = True, remove_hidden: bool = True,
              remove_white_text: bool = False, strip_metadata: bool = True, remove_attachments: bool = True,
              remove_javascript: bool = True, max_pages: int = 2000) -> CleanOutcome:
    """Writes the cleaned NEW file `output` (never `path`) and verifies it by reading it back."""
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, NameObject

    path, output = Path(path), Path(output)
    if output.resolve() == path.resolve():
        raise PdfCheckError("the cleaned copy must be a new file, not the original")
    reader = open_reader(io.BytesIO(path.read_bytes()))
    if len(reader.pages) > max_pages:
        raise PdfCheckError(f"too many pages to clean ({len(reader.pages)} > {max_pages})")
    report = PdfReport(path.name, len(reader.pages))
    writer = PdfWriter(clone_from=reader)
    pages = list(writer.pages)
    scans, interpreter = scan_document(writer, pages)
    check_pages(report, scans, pages)
    outcome = CleanOutcome()
    areas: list[tuple[int, tuple]] = []
    for number, box, origin in report.areas:
        if origin == "Redact annotation" and apply_redact_annotations or origin != "Redact annotation" and cover_detected:
            areas.append((number, box))
    for given in boxes or []:
        try:
            number = int(given.get("page", 0))
            x0, y0, x1, y1 = (float(v) for v in given.get("rect", []))
        except (TypeError, ValueError, AttributeError):
            outcome.warnings.append(f"box {given!r} ignored: give {{\"page\": n, \"rect\": [x0, y0, x1, y1]}}")
            continue
        if not 1 <= number <= len(pages):
            outcome.warnings.append(f"box on page {number} ignored: the PDF has {len(pages)} pages")
            continue
        areas.append((number, (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))))
    removed: dict[tuple[int, int], set[int]] = {}
    removed_text: dict[tuple[int, int], str] = {}

    def remove(run, index) -> None:
        key = (id(run.unit), run.op_index)
        if index not in removed.setdefault(key, set()):
            removed[key].add(index)
            removed_text[key] = removed_text.get(key, "") + run.glyphs[index].text

    term_boxes: list[tuple[int, tuple]] = []
    for scan in scans:
        page_areas = [box for number, box in areas if number == scan.number]
        for box in page_areas:
            for run, index in _glyphs_in(scan, box):
                remove(run, index)
        for occurrence in _matches_in_page(scan, [t for t in terms or [] if t.strip()]):
            by_run: dict[int, list] = {}
            for run, index in occurrence:
                remove(run, index)
                by_run.setdefault(id(run), []).append(run.glyphs[index].box)
            for glyph_boxes in by_run.values():            # one box per occurrence and run (a line of text)
                term_boxes.append((scan.number, bounds([(b[0], b[1]) for b in glyph_boxes]
                                                       + [(b[2], b[3]) for b in glyph_boxes])))
        if remove_hidden:
            for run in scan.runs:
                for index, glyph in enumerate(run.glyphs):
                    off_page = area(scan.box) and intersection(glyph.box, scan.box) == 0 and area(glyph.box) > 0
                    if run.hidden_layer or off_page or 0 < run.font_size < TINY_FONT:
                        remove(run, index)
        if remove_white_text:
            for run in scan.runs:
                if is_white(run.color) and run.render_mode in (0, 2, 4, 6):
                    for index in range(len(run.glyphs)):
                        if not _dark_background(scan, run, index):
                            remove(run, index)
        # images mostly inside an area are removed; partly inside: reported
        for image in scan.images:
            for box in page_areas:
                overlap = intersection(image.box, box)
                if overlap <= 0:
                    continue
                if overlap >= 0.5 * area(image.box):
                    removed_text.setdefault(("image", id(image)), "")
                    image_drop = removed.setdefault(("drop", id(image.unit)), set())
                    image_drop.add(image.op_index)
                    outcome.images_removed += 1
                else:
                    outcome.warnings.append(f"page {scan.number}: an image ({image.name}) is only partly inside a "
                                            "redaction area: its pixels were NOT edited (check scanned pages)")
                break
    # rewrite every touched stream
    units = {id(unit): unit for scan in scans for unit in scan.units}
    unit_pages = {id(unit): pages[scan.number - 1] for scan in scans for unit in scan.units}
    all_runs = [run for scan in scans for run in scan.runs]
    # the terms also leave the marked-content properties (/ActualText...) of every stream (review 2026-10-29)
    marked = scrub_marked_content(units.values(), [t for t in terms or [] if t.strip()])
    image_digests: set[str] = set()
    for key, unit in units.items():
        drops = removed.get(("drop", key), set())
        if not drops and key not in marked and not any(k[0] == key for k in removed if isinstance(k[0], int)):
            continue
        outcome.removed_glyphs += rewrite_unit(unit, all_runs, {k: v for k, v in removed.items()
                                                                if isinstance(k[0], int) and k[0] == key}, drops)
        if drops:
            # a dropped image leaves the resources too, or its pixels stay in the copy (review 2026-10-29)
            names = {i.name for scan in scans for i in scan.images if i.unit is unit and i.op_index in drops}
            image_digests.update(drop_unused_images(unit, unit_pages[key], names - {"inline image"}))
        if unit.is_page:
            unit.owner.replace_contents(unit.stream)
        else:
            unit.owner.set_data(unit.stream.get_data())
    outcome.redacted_text = [_snip(text, 80) for key, text in removed_text.items()
                             if isinstance(key[0], int) and text.strip()]
    # black boxes over the areas, the Redact annotations applied, annotations inside the areas removed
    draw = {number: [box for n, box in areas if n == number] for number in range(1, len(pages) + 1)}
    for number, box in term_boxes:
        draw[number].append(box)
    for number, page in enumerate(pages, 1):
        if draw[number]:
            _draw_boxes(page, draw[number], writer)
        annotations = page.get("/Annots")
        if annotations is None:
            continue
        kept = []
        for reference in _resolve(annotations):
            annotation = _resolve(reference)
            subtype = str(annotation.get("/Subtype", ""))
            boxes_of = _annotation_boxes(annotation)
            inside = any(intersection(b, area_box) > 0 for b in boxes_of for area_box in draw[number])
            if subtype == "/Redact" and apply_redact_annotations or inside and subtype != "/Link":
                if inside and subtype == "/Widget":
                    clear_widget(annotation)        # its /V and /AP would show the value (review 2026-10-29)
                continue
            kept.append(reference)
        page[NameObject("/Annots")] = ArrayObject(kept)
    outcome.areas = sum(len(v) for v in draw.values())
    _strip_document(writer, outcome, strip_metadata, remove_attachments, remove_javascript)
    replaced = scrub_strings(writer, [t for t in terms or [] if t.strip()])
    if replaced:
        outcome.stripped.append(f"the terms in outlines, annotations, form values and tags ({replaced})")
    try:                                           # what nothing refers to any more is not written
        writer.compress_identical_objects(remove_duplicates=False, remove_unreferenced=True)
    except Exception as exc:                       # noqa: BLE001 - the residue check below still runs
        outcome.warnings.append(f"unreferenced objects not removed ({exc})")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".part")
    try:
        with temporary.open("wb") as handle:
            writer.write(handle)
        temporary.replace(output)
    except BaseException:
        temporary.unlink(missing_ok=True)          # our own half-written temporary file, never a user file
        raise
    outcome.output = output
    if report.truncated:
        outcome.warnings.append("some pages could not be fully interpreted (damaged or too large content): their "
                                "text may not have been redacted")
    del interpreter
    verify_clean(outcome, output, draw, terms or [], strip_metadata, remove_attachments, remove_javascript,
                 image_digests)
    return outcome


def _draw_boxes(page, boxes: list[tuple], writer) -> None:
    """Black rectangles appended to the page content (in default user space: q ... Q wraps the old content)."""
    from pypdf.generic import ContentStream, DecodedStreamObject

    contents = page.get_contents()
    body = contents.get_data() if contents is not None else b""
    paint = b"".join(f"{b[0]:.3f} {b[1]:.3f} {b[2] - b[0]:.3f} {b[3] - b[1]:.3f} re f\n".encode() for b in boxes)
    stream = DecodedStreamObject()
    stream.set_data(b"q\n" + body + b"\nQ\nq 0 0 0 rg\n" + paint + b"Q\n")
    page.replace_contents(ContentStream(stream, writer))


def verify_clean(outcome: CleanOutcome, output: Path, draw: dict[int, list], terms: list[str], strip_metadata: bool,
                 remove_attachments: bool, remove_javascript: bool, image_digests: set[str] = frozenset()) -> None:
    reader = open_reader(io.BytesIO(output.read_bytes()))
    pages = list(reader.pages)
    scans, _ = scan_document(reader, pages)
    left = 0
    for scan in scans:
        for box in draw.get(scan.number, []):
            shrunk = (box[0] + 0.5, box[1] + 0.5, box[2] - 0.5, box[3] - 0.5)
            left += len(_glyphs_in(scan, shrunk))
    outcome.checks.append(f"text left inside the redaction areas: {left} characters")
    unchecked = [scan.number for scan in scans if scan.truncated]
    if unchecked:
        # a page the interpreter could not fully read cannot be proved clean: never reported as verified
        outcome.checks.append("pages that could not be fully checked: " + ", ".join(map(str, unchecked[:20])))
    text = " ".join((page.extract_text() or "") for page in pages).lower()
    compact = re.sub(r"\s+", "", text)
    still = [term for term in terms if term.strip() and (term.lower() in text or
                                                         re.sub(r"\s+", "", term.lower()) in compact)]
    # every decoded string and stream of the copy, not only the page text (review 2026-10-29)
    in_file, images_left = residues(reader, terms, set(image_digests))
    still += [term for term in in_file if term not in still]
    if terms:
        outcome.checks.append("terms still extractable: " + (", ".join(repr(t) for t in still) if still else "none"))
    if image_digests:
        outcome.checks.append(f"removed images still in the file: {images_left}")
    report = PdfReport(output.name, len(pages))
    check_document(report, reader)
    meta_left = bool(report.metadata or report.xmp or report.page_metadata) if strip_metadata else False
    if strip_metadata:
        outcome.checks.append("metadata left: " + ("YES" if meta_left else "none"))
    if remove_attachments:
        outcome.checks.append(f"embedded files left: {len(report.attachments)}")
    if remove_javascript:
        outcome.checks.append(f"JavaScript left: {len(report.javascript)}")
    outcome.verified = (left == 0 and not unchecked and not still and not meta_left and not images_left
                        and (not remove_attachments or not report.attachments)
                        and (not remove_javascript or not report.javascript))
