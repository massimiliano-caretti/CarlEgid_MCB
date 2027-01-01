"""
Print-ready books for the writing agent: the interior PDF of a paperback built to a trim size, checked against the
print-on-demand rules, and the size of the full cover.

  trim sizes   common book formats in inches ("6x9", "5.5x8.5", "a5"...) or "WxHmm" / "WxHin"
  margins      the inside (gutter) margin grows with the page count, the outside / top / bottom ones have a minimum
               (Amazon KDP paperback rules: 24-150 pages 0.375 in, 151-300 0.5, 301-500 0.625, 501-700 0.75, 701-828
               0.875; outside at least 0.25 in, 0.375 in with bleed)
  bleed        pages that print to the edge are 0.125 in wider and 0.25 in taller than the trim (0.125 on the outside,
               top and bottom edges)
  spine        page count x paper thickness (white 0.002252 in, cream 0.0025 in, colour 0.002347 in per page)
  cover        bleed + back + spine + front + bleed wide, trim height + 2 bleeds tall
  build        Pandoc writes the LaTeX source of the interior (book class, the geometry package: paper size, inner /
               outer / top / bottom margins, two-sided) from Markdown / DOCX / ODT; compile_latex (LuaLaTeX, which
               embeds every font) turns it into the PDF, then check verifies it
  check        any PDF read with pypdf: every page size against trim (+ bleed), the page count limits, fonts not
               embedded (the printers reject them), the gutter needed for that page count

Computed rules, never guessed; the result names the rule set (KDP) so the user can compare with another printer.
"""

from __future__ import annotations

import re
from pathlib import Path

POINTS_PER_INCH = 72.0
MM_PER_INCH = 25.4
BLEED_IN = 0.125
TOLERANCE_IN = 0.01
NAMED_TRIMS = {"5x8": (5.0, 8.0), "5.06x7.81": (5.06, 7.81), "5.25x8": (5.25, 8.0), "5.5x8.5": (5.5, 8.5),
               "6x9": (6.0, 9.0), "6.14x9.21": (6.14, 9.21), "7x10": (7.0, 10.0), "8x10": (8.0, 10.0),
               "8.5x11": (8.5, 11.0), "a5": (148 / MM_PER_INCH, 210 / MM_PER_INCH),
               "a4": (210 / MM_PER_INCH, 297 / MM_PER_INCH), "b5": (176 / MM_PER_INCH, 250 / MM_PER_INCH)}
GUTTER = ((150, 0.375), (300, 0.5), (500, 0.625), (700, 0.75), (828, 0.875))
MIN_PAGES, MAX_PAGES = 24, 828
PAPER_IN_PER_PAGE = {"white": 0.002252, "cream": 0.0025, "colour": 0.002347, "color": 0.002347}
STANDARD_14 = {"Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique", "Helvetica", "Helvetica-Bold",
               "Helvetica-Oblique", "Helvetica-BoldOblique", "Times-Roman", "Times-Bold", "Times-Italic",
               "Times-BoldItalic", "Symbol", "ZapfDingbats"}


class PrintError(ValueError):
    pass


def trim_size(text: str) -> tuple[float, float]:
    """(width, height) in inches of "6x9", "a5", "148x210mm", "6 x 9 in"."""
    key = re.sub(r"\s+", "", str(text or "")).lower()
    if key in NAMED_TRIMS:
        return NAMED_TRIMS[key]
    match = re.fullmatch(r"(\d+(?:\.\d+)?)[x×](\d+(?:\.\d+)?)(mm|cm|in|\")?", key.replace(",", "."))
    if not match:
        raise PrintError(f"trim size {text!r}: e.g. 6x9, 5.5x8.5, a5, 148x210mm")
    width, height = float(match.group(1)), float(match.group(2))
    factor = {"mm": 1 / MM_PER_INCH, "cm": 10 / MM_PER_INCH}.get(match.group(3) or "", 1.0)
    width, height = width * factor, height * factor
    if not (3 <= width <= 12 and 4 <= height <= 15):
        raise PrintError("trim size out of the book range (3-12 x 4-15 inches)")
    return width, height


def gutter(pages: int) -> float:
    for limit, margin in GUTTER:
        if pages <= limit:
            return margin
    raise PrintError(f"{pages} pages: more than the {MAX_PAGES} a paperback can hold")


def margins(pages: int, bleed: bool = False) -> dict:
    outside = 0.375 if bleed else 0.25
    return {"inside_in": gutter(max(pages, MIN_PAGES)), "outside_in": outside, "top_in": outside, "bottom_in": outside}


def page_size(trim: tuple[float, float], bleed: bool) -> tuple[float, float]:
    return (trim[0] + BLEED_IN, trim[1] + 2 * BLEED_IN) if bleed else trim


def spine_width(pages: int, paper: str = "white") -> float:
    per_page = PAPER_IN_PER_PAGE.get(str(paper or "white").lower())
    if per_page is None:
        raise PrintError("paper: white, cream or colour")
    return pages * per_page


def cover(trim_text: str, pages: int, paper: str = "white") -> dict:
    trim = trim_size(trim_text)
    # a cover needs its page count: 0 gave a 0 mm spine reported as a success (review 2026-10-29)
    if not 1 <= int(pages) <= MAX_PAGES:
        raise PrintError(f"pages: the book's page count is needed, 1-{MAX_PAGES} (got {pages})")
    spine = spine_width(int(pages), paper)
    width = BLEED_IN + trim[0] + spine + trim[0] + BLEED_IN
    height = trim[1] + 2 * BLEED_IN
    return {"trim_in": [round(trim[0], 3), round(trim[1], 3)], "pages": int(pages), "paper": paper,
            "spine_in": round(spine, 4), "spine_mm": round(spine * MM_PER_INCH, 2),
            "cover_in": [round(width, 4), round(height, 4)],
            "cover_mm": [round(width * MM_PER_INCH, 1), round(height * MM_PER_INCH, 1)],
            # KDP allows spine text only on books of MORE than 79 pages (review 2026-10-29)
            "spine_text": "allowed" if pages > 79 else "not allowed up to 79 pages (KDP: more than 79 needed)",
            "rule_set": "Amazon KDP paperback"}


def build_command(pandoc: str, source: Path, target: Path, trim_text: str, pages_estimate: int, bleed: bool,
                  font: str = "") -> list[str]:
    """The Pandoc command writing the interior's LaTeX (book class, the geometry of the trim and margins; the top and
    bottom margins get 0.25 in more for the running head and the page number)."""
    trim = trim_size(trim_text)
    paper = page_size(trim, bleed)
    m = margins(pages_estimate, bleed)
    extra = BLEED_IN if bleed else 0.0            # the bleed lies outside the trim on the outer, top and bottom edges
    geometry = (f"paperwidth={paper[0]:.4f}in,paperheight={paper[1]:.4f}in,inner={m['inside_in']:.3f}in,"
                f"outer={m['outside_in'] + extra:.3f}in,top={m['top_in'] + 0.25 + extra:.3f}in,"
                f"bottom={m['bottom_in'] + 0.25 + extra:.3f}in,twoside")
    command = [pandoc, str(source), "-t", "latex", "--standalone", "-o", str(target), "-V", "documentclass=book",
               "-V", "classoption=openright", "-V", f"geometry:{geometry}", "--sandbox"]
    if font:
        command += ["-V", f"mainfont={font}"]
    return command


def _fonts(reader) -> tuple[set[str], set[str]]:
    """(embedded, not embedded) font names of a PDF."""
    embedded, missing = set(), set()
    for page in reader.pages:
        resources = page.get("/Resources") or {}
        fonts = resources.get("/Font") if hasattr(resources, "get") else None
        if not fonts:
            continue
        for ref in fonts.values():
            font = ref.get_object()
            name = str(font.get("/BaseFont") or "").lstrip("/")
            descendants = font.get("/DescendantFonts")
            target = descendants[0].get_object() if descendants else font
            descriptor = target.get("/FontDescriptor")
            descriptor = descriptor.get_object() if descriptor is not None else None
            if str(font.get("/Subtype")) == "/Type3" or (
                    descriptor is not None and any(k in descriptor for k in ("/FontFile", "/FontFile2", "/FontFile3"))):
                embedded.add(name)
            else:
                missing.add(name)
    return embedded, missing


def check_pdf(path: Path, trim_text: str, bleed: bool = False, paper: str = "white") -> dict:
    from pypdf import PdfReader

    trim = trim_size(trim_text)
    expected = page_size(trim, bleed)
    reader = PdfReader(str(path))
    pages = len(reader.pages)
    wrong = []
    for number, page in enumerate(reader.pages, start=1):
        box = page.mediabox
        width = float(box.width) / POINTS_PER_INCH
        height = float(box.height) / POINTS_PER_INCH
        if abs(width - expected[0]) > TOLERANCE_IN or abs(height - expected[1]) > TOLERANCE_IN:
            wrong.append({"page": number, "size_in": [round(width, 3), round(height, 3)]})
    embedded, missing = _fonts(reader)
    issues = []
    if wrong:
        issues.append(f"{len(wrong)} page(s) are not {expected[0]:.3f} x {expected[1]:.3f} in "
                      f"({'trim + bleed' if bleed else 'the trim size'})")
    if pages < MIN_PAGES:
        issues.append(f"{pages} pages: a paperback needs at least {MIN_PAGES}")
    if pages > MAX_PAGES:
        issues.append(f"{pages} pages: more than {MAX_PAGES}")
    if missing:
        issues.append("fonts not embedded: " + ", ".join(sorted(missing)[:10])
                      + (" (standard PDF fonts are not embedded either: printers reject them)"
                         if missing & STANDARD_14 else ""))
    if pages % 2:
        issues.append("odd page count: the printer adds a blank last page")
    result = {"file": Path(path).name, "pages": pages, "expected_page_in": [round(expected[0], 3), round(expected[1], 3)],
              "bleed": bleed, "pages_with_another_size": wrong[:20], "fonts_embedded": sorted(embedded)[:30],
              "fonts_not_embedded": sorted(missing), "issues": issues, "ready": not issues,
              "rule_set": "Amazon KDP paperback (other printers: compare their trim, bleed and gutter rules)"}
    if MIN_PAGES <= pages <= MAX_PAGES:
        result["required_margins_in"] = margins(pages, bleed)
        result["cover"] = cover(trim_text, pages, paper)
        result["note"] = ("margins are not measured from the page content: check that no text falls inside the "
                          "required inside / outside margins")
    return result
