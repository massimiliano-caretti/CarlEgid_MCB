"""
Design checks, all measured on the file:

- print preflight of a raster picture: pixels, colour mode, embedded ICC profile, stored resolution, transparency, the
  effective ppi at the print size (with bleed) against the ppi wanted (300 by default, or the ppi the eye resolves
  at the viewing distance), the aspect ratio against the trim size;
- print preflight of a PDF (pypdf): page size, TrimBox / BleedBox and the bleed on each side in mm, PDF/X version
  and output intent, fonts embedded or not, encryption;
- SVG: size and units, fonts named, text left as text (needs the fonts or outlines for print), embedded / external
  pictures, colours used;
- brand consistency: every colour of the design (SVG paint, PDF not covered, raster dominant colours over a share of
  the area) matched to the nearest brand colour by CIEDE2000 within a tolerance; fonts against the brand fonts;
- font licence: the licence and embedding permission stored in the font itself (name table, OS/2 fsType) and a
  family of known free licences recognised in it. A font without licence text is reported as "unknown": the user
  must check its source.
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.domains.arts.graphics import DesignError, colour, sizes

PAINT_ATTRIBUTES = ("fill", "stroke", "stop-color", "color", "flood-color", "lighting-color")
CSS_PAINT = re.compile(r"(?:fill|stroke|stop-color|color|flood-color)\s*:\s*([^;}\"]+)", re.IGNORECASE)
SKIPPED_PAINTS = {"none", "transparent", "currentcolor", "inherit", "initial", "unset", ""}
FREE_LICENCES = (("SIL Open Font License", ("open font license", "openfontlicense", "scripts.sil.org/ofl", "ofl")),
                 ("Apache License 2.0", ("apache license", "apache.org/licenses")),
                 ("Ubuntu Font Licence", ("ubuntu font licence", "ubuntu font license")),
                 ("GPL with font exception", ("font exception", "gnu general public license")),
                 ("Bitstream Vera / DejaVu licence", ("bitstream vera", "dejavu")),
                 ("Creative Commons", ("creative commons", "creativecommons.org")),
                 ("Public domain / CC0", ("public domain", "cc0")),
                 ("MIT", ("mit license",)))
MIN_SHARE = 0.02


# --------------------------------------------------------------------------- #
# Raster pictures
# --------------------------------------------------------------------------- #

def raster_preflight(path: Path, width_mm: float | None = None, height_mm: float | None = None,
                     bleed_mm: float = 0.0, ppi_wanted: float | None = None,
                     viewing_distance_m: float | None = None) -> dict:
    from PIL import Image, ImageCms

    from engine.formats.graphics import check_pixels

    with Image.open(path) as image:
        check_pixels(image.width, image.height)
        report = {"file": Path(path).name, "format": image.format, "pixels": [image.width, image.height],
                  "mode": image.mode, "colour_space": {"CMYK": "CMYK", "RGB": "RGB", "RGBA": "RGB + alpha",
                                                       "L": "greyscale", "LA": "greyscale + alpha",
                                                       "P": "indexed (palette)", "1": "bitmap"}.get(image.mode,
                                                                                                    image.mode),
                  "transparency": image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info}
        dpi = image.info.get("dpi")
        report["stored_ppi"] = [round(float(v), 1) for v in dpi] if dpi else None
        profile = image.info.get("icc_profile")
        if profile:
            try:
                import io

                report["icc_profile"] = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(profile)))
                report["icc_profile"] = report["icc_profile"].strip()
            except (OSError, ValueError, TypeError):
                report["icc_profile"] = "embedded (unreadable)"
        else:
            report["icc_profile"] = None
        width_px, height_px = image.width, image.height
    issues = []
    if width_mm and height_mm:
        full_w, full_h = width_mm + 2 * bleed_mm, height_mm + 2 * bleed_mm
        wanted = float(ppi_wanted) if ppi_wanted else (
            round(sizes.ppi_for_distance(viewing_distance_m), 1) if viewing_distance_m else 300.0)
        effective = sizes.effective_ppi(width_px, height_px, full_w, full_h)
        report["print"] = {"size_with_bleed_mm": [full_w, full_h], "ppi_wanted": wanted, **effective,
                           "pixels_needed": [sizes.mm_to_px(full_w, wanted), sizes.mm_to_px(full_h, wanted)]}
        if effective["ppi"] < wanted:
            issues.append(f"resolution too low: {effective['ppi']} ppi at {full_w:g} x {full_h:g} mm, {wanted:g} "
                          "wanted (it will look soft; upscaling does not add real detail)")
        if effective["aspect_mismatch_percent"] > 1.0:
            issues.append(f"the picture's proportions differ from the page by {effective['aspect_mismatch_percent']}%:"
                          " it must be cropped (or it would be stretched)")
    if width_mm and height_mm and report["mode"] != "CMYK":
        issues.append("RGB / other colour mode: offset printing needs CMYK through the printer's ICC profile "
                      "(graphics_print converts it); digital printers often accept RGB — ask the printer")
    if width_mm and height_mm and report["transparency"]:
        issues.append("has transparency: flatten it for print (PDF/X-1a does not allow transparency)")
    report["issues"] = issues
    return report


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #

def _box_mm(box) -> list[float]:
    return [round(float(v) * 25.4 / 72, 2) for v in (box.left, box.bottom, box.right, box.top)]


def pdf_preflight(path: Path, bleed_mm: float = 3.0, max_pages: int = 50) -> dict:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
    except (PdfReadError, OSError, ValueError) as exc:
        raise DesignError(f"the PDF could not be read: {exc}") from exc
    report = {"file": Path(path).name, "pages": len(reader.pages), "encrypted": bool(reader.is_encrypted)}
    if reader.is_encrypted:
        report["issues"] = ["encrypted PDF: printers usually refuse it"]
        return report
    info = reader.metadata or {}
    root = reader.trailer["/Root"]
    pdfx = str(info.get("/GTS_PDFXVersion") or "")
    intents = []
    for intent in (root.get("/OutputIntents") or []):
        intent = intent.get_object()
        intents.append(str(intent.get("/OutputConditionIdentifier") or intent.get("/Info") or "?"))
    report.update({"pdfx_version": pdfx or None, "output_intents": intents, "producer": str(info.get("/Producer") or "")})
    issues, pages, fonts = [], [], {}
    for number, page in enumerate(reader.pages[:max_pages], start=1):
        media, trim, bleed = page.mediabox, page.trimbox, page.bleedbox
        entry = {"page": number, "media_mm": _box_mm(media), "trim_mm": _box_mm(trim), "bleed_box_mm": _box_mm(bleed)}
        trim_mm, bleed_box = _box_mm(trim), _box_mm(bleed)
        sides = [round(trim_mm[0] - bleed_box[0], 2), round(trim_mm[1] - bleed_box[1], 2),
                 round(bleed_box[2] - trim_mm[2], 2), round(bleed_box[3] - trim_mm[3], 2)]
        entry["trim_size_mm"] = [round(trim_mm[2] - trim_mm[0], 2), round(trim_mm[3] - trim_mm[1], 2)]
        entry["bleed_each_side_mm"] = sides
        if "/TrimBox" not in page:
            issues.append(f"page {number}: no TrimBox (the printer cannot tell the finished size from the bleed)")
        elif min(sides) + 0.01 < bleed_mm:
            issues.append(f"page {number}: bleed {min(sides):g} mm, {bleed_mm:g} mm wanted")
        pages.append(entry)
        resources = page.get("/Resources")
        resources = resources.get_object() if resources is not None else {}
        for font in (resources.get("/Font") or {}).values():
            font = font.get_object()
            name = str(font.get("/BaseFont") or "?").lstrip("/")
            descriptor = font.get("/FontDescriptor")
            if descriptor is None and font.get("/DescendantFonts"):
                descendant = font["/DescendantFonts"][0].get_object()
                descriptor = descendant.get("/FontDescriptor")
            descriptor = descriptor.get_object() if descriptor is not None else {}
            embedded = any(key in descriptor for key in ("/FontFile", "/FontFile2", "/FontFile3"))
            fonts[name] = fonts.get(name, False) or embedded
    report["page_boxes"] = pages
    report["fonts"] = [{"name": name, "embedded": embedded} for name, embedded in sorted(fonts.items())]
    for name, embedded in sorted(fonts.items()):
        if not embedded:
            issues.append(f"font {name} is not embedded")
    if not pdfx:
        issues.append("not a PDF/X file (ask the printer which standard they want: PDF/X-1a, X-3 or X-4)")
    report["issues"] = issues
    return report


# --------------------------------------------------------------------------- #
# SVG
# --------------------------------------------------------------------------- #

def svg_colours(root) -> dict[str, int]:
    """Every solid paint of an SVG (attributes, inline styles, <style> sheets) -> number of uses, as #RRGGBB."""
    from engine.formats.graphics.svg import local

    found: dict[str, int] = {}

    def add(value: str) -> None:
        text = str(value or "").strip().strip("'\"")
        if text.lower() in SKIPPED_PAINTS or text.lower().startswith(("url(", "var(")):
            return
        try:
            key = colour.hex_of(colour.parse(text.split("!")[0].strip()))
        except DesignError:
            return
        found[key] = found.get(key, 0) + 1

    for element in root.iter():
        for name in PAINT_ATTRIBUTES:
            if element.get(name) is not None:
                add(element.get(name))
        for match in CSS_PAINT.finditer(element.get("style") or ""):
            add(match.group(1))
        if local(element.tag) == "style":
            for match in CSS_PAINT.finditer(element.text or ""):
                add(match.group(1))
    return dict(sorted(found.items(), key=lambda item: -item[1]))


def svg_preflight(path: Path) -> dict:
    from engine.formats.graphics.svg import parse_svg, read_svg_data, svg_bytes

    data = svg_bytes(path)
    info = read_svg_data(data)
    root = parse_svg(data)
    issues = []
    if info.elements.get("text", 0):
        issues.append(f"{info.elements['text']} text elements: for print, outline the text (Inkscape: "
                      "graphics_export text_to_path) or make sure the fonts are installed / embedded")
    if info.external_refs:
        issues.append(f"{len(info.external_refs)} external references (linked files or URLs): embed them")
    if not info.view_box:
        issues.append("no viewBox: the drawing does not scale cleanly")
    return {"file": Path(path).name, "size": [info.width, info.height], "width_attr": info.width_attr,
            "height_attr": info.height_attr, "view_box": list(info.view_box) if info.view_box else None,
            "elements": dict(info.elements.most_common(12)), "fonts": info.fonts,
            "embedded_images": info.embedded_images, "external_refs": info.external_refs[:20],
            "colours": svg_colours(root), "issues": issues}


# --------------------------------------------------------------------------- #
# Brand consistency
# --------------------------------------------------------------------------- #

def raster_colours(image, count: int = 12) -> dict[str, float]:
    """Dominant colours of the visible pixels -> share of the visible area (median cut)."""
    rgba = image.convert("RGBA")
    rgba.thumbnail((400, 400))
    pixels = [p[:3] for p in rgba.getdata() if p[3] > 128]
    if not pixels:
        return {}
    from PIL import Image

    strip = Image.new("RGB", (len(pixels), 1))
    strip.putdata(pixels)
    quantized = strip.quantize(colors=max(2, min(64, int(count))))
    palette = quantized.getpalette()
    shares = {}
    for amount, index in sorted(quantized.getcolors(), reverse=True):
        key = colour.hex_of(palette[3 * index:3 * index + 3])
        shares[key] = shares.get(key, 0.0) + amount / len(pixels)
    return {key: round(value, 4) for key, value in shares.items()}


def _font_key(name: str) -> str:
    name = re.sub(r"^[A-Z]{6}\+", "", str(name or ""))          # PDF subset prefix ABCDEF+
    name = re.split(r"[-,]", name)[0]
    return re.sub(r"[^a-z0-9]", "", name.lower())


def brand_check(colours_used: dict, brand_colours: list, tolerance: float = 3.0, fonts_used: list | None = None,
                brand_fonts: list | None = None, neutral_ok: bool = True, min_share: float = MIN_SHARE) -> dict:
    """
    Each design colour matched to the nearest brand colour (CIEDE2000 <= tolerance passes). colours_used maps #RRGGBB
    to a count (SVG) or an area share (raster: shares under min_share are anti-aliasing, not checked). Pure neutrals
    (white, black, greys) pass when neutral_ok.
    """
    brand = [colour.parse(value) for value in brand_colours]
    if not brand:
        raise DesignError("brand_colours: give the brand palette")
    results, off_brand = [], []
    shares = all(isinstance(value, float) for value in colours_used.values())
    for key, amount in colours_used.items():
        if shares and amount < min_share:
            continue
        rgb = colour.parse(key)
        index, distance = colour.nearest(rgb, brand)
        _h, saturation, _l = colour.hsl(rgb)
        neutral = neutral_ok and saturation < 4
        ok = distance <= tolerance or neutral
        entry = {"colour": key, "nearest_brand": colour.hex_of(brand[index]), "delta_e": round(distance, 2),
                 "ok": ok, ("share" if shares else "uses"): amount}
        if neutral and distance > tolerance:
            entry["note"] = "neutral (white / black / grey)"
        results.append(entry)
        if not ok:
            off_brand.append(key)
    report = {"tolerance_delta_e": tolerance, "colours": results, "off_brand_colours": off_brand}
    if brand_fonts is not None and fonts_used is not None:
        allowed = {_font_key(name) for name in brand_fonts}
        generic = {"serif", "sansserif", "monospace", "cursive", "fantasy", "systemui"}
        unknown = sorted({name for name in fonts_used if _font_key(name) not in allowed | generic})
        report["fonts_used"] = sorted(set(fonts_used))
        report["off_brand_fonts"] = unknown
    report["consistent"] = not off_brand and not report.get("off_brand_fonts")
    return report


# --------------------------------------------------------------------------- #
# Fonts
# --------------------------------------------------------------------------- #

def font_licence(path: Path, python=None) -> list[dict]:
    from engine.formats.graphics.fonts import embedding_text, read_font

    font_file = read_font(path, python)
    reports = []
    for info in font_file.fonts:
        text = " ".join(info.names.get(key, "") for key in ("licence", "licence URL", "copyright")).lower()
        kinds = [label for label, needles in FREE_LICENCES if any(needle in text for needle in needles)]
        restricted = (info.fs_type & 0x000F) == 2
        reports.append({"font": info.display_name, "licence_text": info.names.get("licence", "")[:400],
                        "licence_url": info.names.get("licence URL", ""), "recognised_free_licence": kinds,
                        "embedding": embedding_text(info.fs_type), "embedding_allowed": not restricted,
                        "trademark": info.names.get("trademark", ""), "vendor": info.vendor,
                        "verdict": ("free licence named in the font (" + ", ".join(kinds) + "); keep its licence "
                                    "file with the project") if kinds else
                                   "no free licence recognised in the font: check where it came from before using "
                                   "it commercially"})
    return reports
